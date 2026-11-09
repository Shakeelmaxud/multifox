"""Key derivation and authenticated encryption for the vault.

* KDF: argon2id (``argon2-cffi``), OWASP-style parameters — time cost 3,
  64 MiB memory, 4 lanes. Memory-hard, so a stolen ``vault.json`` cannot
  be brute-forced cheaply on a GPU.
* Cipher: AES-256-GCM (``cryptography`` — already a dependency via the
  licence service's Ed25519 code). A fresh random 96-bit nonce is used
  for every encryption; the 128-bit GCM tag authenticates the payload,
  so a wrong master password fails decryption instead of producing
  garbage that looks valid.
"""

from __future__ import annotations

import os
import secrets

from argon2.low_level import Type, hash_secret_raw
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ARGON2_TIME_COST = 3
ARGON2_MEMORY_COST_KIB = 65536  # 64 MiB
ARGON2_PARALLELISM = 4
ARGON2_SALT_LEN = 16
KEY_LEN = 32  # AES-256
NONCE_LEN = 12  # 96-bit GCM nonce
VERSION = 19  # argon2 version identifier (0x13)


def derive_key(
    password: str,
    salt: bytes,
    *,
    time_cost: int = ARGON2_TIME_COST,
    memory_cost_kib: int = ARGON2_MEMORY_COST_KIB,
    parallelism: int = ARGON2_PARALLELISM,
) -> bytearray:
    """Derive a 32-byte key from *password* with argon2id.

    Returns a ``bytearray`` so the caller can zero it when done (see
    :func:`wipe`); ``bytes`` is immutable and cannot be wiped.
    """
    raw = hash_secret_raw(
        password.encode("utf-8"),
        salt,
        time_cost=time_cost,
        memory_cost=memory_cost_kib,
        parallelism=parallelism,
        hash_len=KEY_LEN,
        type=Type.ID,
        version=VERSION,
    )
    return bytearray(raw)


def new_salt() -> bytes:
    return secrets.token_bytes(ARGON2_SALT_LEN)


def encrypt(key: bytes | bytearray, plaintext: bytes) -> tuple[bytes, bytes]:
    """AES-256-GCM encrypt; returns ``(nonce, ciphertext)``.

    The returned ciphertext has the 16-byte GCM tag appended by AESGCM.
    """
    nonce = os.urandom(NONCE_LEN)
    return nonce, AESGCM(bytes(key)).encrypt(nonce, plaintext, None)


def decrypt(key: bytes | bytearray, nonce: bytes, ciphertext: bytes) -> bytes:
    """AES-256-GCM decrypt; raises :class:`InvalidTag` on a wrong key."""
    return AESGCM(bytes(key)).decrypt(nonce, ciphertext, None)


def wipe(buf: bytearray | None) -> None:
    """Overwrite a key buffer with zeros in place (best effort)."""
    if buf is None:
        return
    for i in range(len(buf)):
        buf[i] = 0
