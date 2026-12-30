"""Envelope encryption for secrets stored in Nimbora's database.

A key-encryption key (KEK, ``NIMBORA_SECRETS_KEY``) wraps one data key per organization; data
keys encrypt values. Everything is AES-256-GCM with random 96-bit nonces. Callers pass
associated data that names what a ciphertext belongs to, so a ciphertext copied to another row
fails to decrypt.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_BYTES = 32
NONCE_BYTES = 12
_VERSION = b"\x01"  # format byte, so the layout can change later


class CryptoError(Exception):
    """Raised for unusable keys and ciphertexts that fail authentication. Messages are safe."""


def parse_key(value: str) -> bytes:
    """A base64 (standard or URL-safe) 32-byte key."""
    try:
        raw = base64.b64decode(value.strip() + "=" * (-len(value.strip()) % 4), altchars=b"-_")
    except (binascii.Error, ValueError) as exc:
        raise CryptoError("The key must be base64.") from exc
    if len(raw) != KEY_BYTES:
        raise CryptoError("The key must be 32 bytes (44 base64 characters).")
    return raw


def key_id(key: bytes) -> str:
    """A short, non-secret identifier for a key (to know which KEK wrapped a data key)."""
    return hashlib.sha256(b"nimbora-kek-id:" + key).hexdigest()[:16]


def generate_key() -> bytes:
    return os.urandom(KEY_BYTES)


def seal(key: bytes, plaintext: bytes, associated_data: bytes) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    return _VERSION + nonce + AESGCM(key).encrypt(nonce, plaintext, associated_data)


def open_(key: bytes, sealed: bytes, associated_data: bytes) -> bytes:
    if len(sealed) < 1 + NONCE_BYTES + 16 or sealed[:1] != _VERSION:
        raise CryptoError("Unknown ciphertext format.")
    nonce, body = sealed[1 : 1 + NONCE_BYTES], sealed[1 + NONCE_BYTES :]
    try:
        return AESGCM(key).decrypt(nonce, body, associated_data)
    except InvalidTag as exc:
        raise CryptoError("The ciphertext does not match its key or its associated data.") from exc


@dataclass(frozen=True, slots=True)
class Kek:
    key: bytes

    @property
    def id(self) -> str:
        return key_id(self.key)

    def wrap(self, data_key: bytes, org_id: str) -> bytes:
        return seal(self.key, data_key, f"nimbora-data-key:{org_id}".encode())

    def unwrap(self, wrapped: bytes, org_id: str) -> bytes:
        return open_(self.key, wrapped, f"nimbora-data-key:{org_id}".encode())
