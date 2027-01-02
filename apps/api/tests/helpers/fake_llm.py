"""A fake OpenAI-compatible chat completions server that records requests and returns a set
answer (or an error status). ``script`` queues replies first: a string is a text answer, a list
of ``(name, arguments)`` pairs is a reply with tool calls (arguments may be a raw string)."""

from __future__ import annotations

import asyncio
import contextlib
import json
from dataclasses import dataclass, field
from typing import Any

from tests.helpers.caddy_process import free_port


@dataclass
class FakeLlm:
    answer: str = "The build failed because the module 'express' is not installed."
    status: int = 200
    delay: float = 0  # seconds before answering
    port: int = field(default_factory=free_port)
    requests: list[dict[str, Any]] = field(default_factory=list)
    script: list[str | list[tuple[str, Any]]] = field(default_factory=list)
    headers: list[dict[str, str]] = field(default_factory=list)
    _server: asyncio.Server | None = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with contextlib.suppress(Exception):
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head.decode().split("\r\n")
            headers = {
                k.strip().lower(): v.strip()
                for k, _, v in (h.partition(":") for h in lines[1:] if h)
            }
            body = json.loads(await reader.readexactly(int(headers.get("content-length", "0"))))
            self.requests.append(body)
            self.headers.append(headers)
            if self.delay:
                await asyncio.sleep(self.delay)
            out = json.dumps(
                {"model": body.get("model"), "choices": [{"message": self._message()}]}
                if self.status == 200 else {"error": {"message": "nope"}}
            ).encode()  # fmt: skip
            writer.write(
                f"HTTP/1.1 {self.status} X\r\nContent-Type: application/json\r\n"
                f"Content-Length: {len(out)}\r\nConnection: close\r\n\r\n".encode()
                + out
            )
            await writer.drain()
        writer.close()

    def _message(self) -> dict[str, Any]:
        reply = self.script.pop(0) if self.script else self.answer
        if isinstance(reply, str):
            return {"role": "assistant", "content": reply}
        n = len(self.requests)
        return {
            "role": "assistant", "content": None,
            "tool_calls": [
                {"id": f"call_{n}_{i}", "type": "function",
                 "function": {"name": name,
                              "arguments": args if isinstance(args, str) else json.dumps(args)}}
                for i, (name, args) in enumerate(reply)
            ],
        }  # fmt: skip

    async def __aenter__(self) -> FakeLlm:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", self.port)
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._server:
            self._server.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._server.wait_closed(), 2)
