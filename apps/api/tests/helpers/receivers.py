"""Local notification receivers for tests: an SMTP server (STARTTLS, AUTH PLAIN) and an
HTTP(S) webhook endpoint. Both record what they receive."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import ssl
from dataclasses import dataclass, field
from email import message_from_bytes
from email.message import Message
from pathlib import Path
from typing import Any

from tests.helpers.caddy_process import free_port


@dataclass
class Mail:
    sender: str
    recipients: list[str]
    message: Message
    tls: bool
    user: str | None


@dataclass
class SmtpServer:
    """Speaks just enough SMTP for smtplib: EHLO, STARTTLS, AUTH PLAIN, MAIL, RCPT, DATA."""

    cert: Path
    key: Path
    user: str = "nimbora"
    password: str = "smtp-pass"
    port: int = field(default_factory=free_port)
    mails: list[Mail] = field(default_factory=list)
    _server: asyncio.Server | None = None

    async def _session(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        tls, user, sender, rcpts = False, None, "", []

        async def reply(line: str) -> None:
            writer.write(line.encode() + b"\r\n")
            await writer.drain()

        await reply("220 test-smtp ready")
        while True:
            raw = await reader.readline()
            if not raw:
                return
            line = raw.decode(errors="replace").rstrip("\r\n")
            verb = line.split(" ", 1)[0].upper()
            if verb == "EHLO":
                extras = ["250-AUTH PLAIN"] if tls else ["250-STARTTLS"]
                for x in ["250-test-smtp", *extras]:
                    await reply(x)
                await reply("250 8BITMIME")
            elif verb == "STARTTLS":
                await reply("220 go ahead")
                ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
                ctx.load_cert_chain(str(self.cert), str(self.key))
                await writer.start_tls(ctx)
                tls = True
            elif verb == "AUTH":
                parts = line.split(" ")
                creds = base64.b64decode(parts[2]).split(b"\0") if len(parts) > 2 else []
                if tls and creds[1:] == [self.user.encode(), self.password.encode()]:
                    user = self.user
                    await reply("235 ok")
                else:
                    await reply("535 no")
            elif verb == "MAIL":
                sender = line.split(":", 1)[1].strip().strip("<>").split(">")[0]
                await reply("250 ok")
            elif verb == "RCPT":
                rcpts.append(line.split(":", 1)[1].strip().strip("<>"))
                await reply("250 ok")
            elif verb == "DATA":
                await reply("354 end with .")
                data = bytearray()
                while True:
                    chunk = await reader.readline()
                    if chunk in (b".\r\n", b""):
                        break
                    data += chunk[1:] if chunk.startswith(b"..") else chunk
                self.mails.append(Mail(sender, rcpts, message_from_bytes(bytes(data)), tls, user))
                rcpts = []
                await reply("250 queued")
            elif verb == "QUIT":
                await reply("221 bye")
                writer.close()
                return
            else:  # RSET, NOOP
                await reply("250 ok")

    async def __aenter__(self) -> SmtpServer:
        self._server = await asyncio.start_server(self._session, "127.0.0.1", self.port)
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._server:
            self._server.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._server.wait_closed(), 2)


@dataclass
class Hook:
    path: str
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)


@dataclass
class WebhookServer:
    """Accepts POSTs; ``status`` sets the answer (e.g. 302 to test that redirects fail)."""

    cert: Path | None = None
    key: Path | None = None
    status: int = 200
    port: int = field(default_factory=free_port)
    hooks: list[Hook] = field(default_factory=list)
    _server: asyncio.Server | None = None

    @property
    def url(self) -> str:
        scheme = "https" if self.cert else "http"
        return f"{scheme}://localhost:{self.port}/hooks/abc?token=secret-token"

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with contextlib.suppress(Exception):
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head.decode().split("\r\n")
            path = lines[0].split(" ")[1]
            headers = {
                k.strip().lower(): v.strip()
                for k, _, v in (h.partition(":") for h in lines[1:] if h)
            }
            body = await reader.readexactly(int(headers.get("content-length", "0")))
            self.hooks.append(Hook(path, headers, body))
            extra = "Location: https://example.com/\r\n" if 300 <= self.status < 400 else ""
            writer.write(
                f"HTTP/1.1 {self.status} X\r\n{extra}Content-Length: 2\r\n"
                "Connection: close\r\n\r\nok".encode()
            )
            await writer.drain()
        writer.close()

    async def __aenter__(self) -> WebhookServer:
        ctx = None
        if self.cert and self.key:
            ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            ctx.load_cert_chain(str(self.cert), str(self.key))
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", self.port, ssl=ctx)
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._server:
            self._server.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._server.wait_closed(), 2)


async def wait_until(predicate: Any, timeout: float = 30) -> None:  # noqa: ASYNC109
    for _ in range(int(timeout * 10)):
        if predicate():
            return
        await asyncio.sleep(0.1)
    raise AssertionError("timed out waiting")
