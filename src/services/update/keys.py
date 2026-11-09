"""Ed25519 keys for SIGNED MultiFox updates.

This is a SEPARATE keypair from the licence keys (``src/services/licence/``):
the licence keypair mints customer keys, this one signs release manifests.
The owner holds the update private key; the app embeds only the public key.

Manifest signature
------------------
The signature covers the canonical bytes of the release manifest::

    b"{version}\\n{sha256}\\n{url}"

i.e. the three manifest fields joined by newlines, UTF-8 encoded. The
signing script (``scripts/sign_update.py``) and the verifier here both use
:func:`src.services.update.manifest.canonical_bytes`, so they agree
byte-for-byte by construction. A signature is only valid for exactly that
triple: changing the version, the hash or the download URL invalidates it.

Owner setup
-----------
The owner generates their keypair ONCE with ``scripts/sign_update.py``
(``init`` command). That script stores the private key OUTSIDE this repo and
prints the public key. The owner then replaces the ``UPDATE_PUBLIC_KEY_B64``
placeholder below with their real public key (base64 of the 32 raw public-key
bytes, as printed by the script) and ships the app. Until it is replaced,
no manifest verifies (the placeholder is 32 zero bytes, which is not a real
key), so the app never offers an update. This is the ProfileDesk lesson:
an unsigned update, a wrong signature, or a tampered file is NEVER
installed — the update is refused and the app stays on its current version.

This module never touches the network and never stores anything: it only
generates keypairs (owner side), signs (owner side, needs the private key)
and verifies (app side, needs only the public key in ``UPDATE_PUBLIC_KEY_B64``).
"""

from __future__ import annotations

import base64

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

# ---------------------------------------------------------------------------
# Real owner public key (generated 2026-11-09; private key held by the owner,
# never in this repo). This key is NOT the licence keypair.
UPDATE_PUBLIC_KEY_B64 = "wTqMi33FxGRoq6BUbYlTD3cU7FpBlJ2w16sCoHNzBJU="


class UpdateKeyError(ValueError):
    """Base class for update-key problems."""


class InvalidUpdateSignatureError(UpdateKeyError):
    """Manifest signature missing, malformed or not valid for this key."""


def generate_keypair() -> tuple[bytes, str]:
    """Generate a fresh Ed25519 keypair.

    Returns ``(private_pem_bytes, public_b64)`` where ``public_b64`` is the
    standard-base64 encoding of the 32 raw public-key bytes — the value that
    goes into ``UPDATE_PUBLIC_KEY_B64`` above.
    """
    private = Ed25519PrivateKey.generate()
    private_pem = private.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    public_raw = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return private_pem, base64.b64encode(public_raw).decode("ascii")


def load_private_key(private_pem: bytes) -> Ed25519PrivateKey:
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    key = load_pem_private_key(private_pem, password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise UpdateKeyError("private key file is not an Ed25519 key")
    return key


def load_public_key(public_b64: str) -> Ed25519PublicKey:
    try:
        raw = base64.b64decode(public_b64, validate=True)
    except Exception as exc:  # noqa: BLE001 - any decode failure is an invalid key
        raise UpdateKeyError(f"public key is not valid base64: {exc}") from exc
    if len(raw) != 32:
        raise UpdateKeyError("public key must decode to exactly 32 bytes")
    return Ed25519PublicKey.from_public_bytes(raw)


def sign_canonical(canonical: bytes, private_key: Ed25519PrivateKey) -> bytes:
    """Sign canonical manifest bytes. Owner side only (needs private key)."""
    return private_key.sign(canonical)


def verify_canonical(
    canonical: bytes,
    signature: bytes,
    public_key_b64: str = UPDATE_PUBLIC_KEY_B64,
) -> None:
    """Verify an Ed25519 signature over canonical manifest bytes.

    Raises :class:`InvalidUpdateSignatureError` on any failure. The
    placeholder public key (32 zero bytes) is not a real key, so nothing
    verifies until the owner replaces it.
    """
    public_key = load_public_key(public_key_b64)
    try:
        public_key.verify(signature, canonical)
    except InvalidSignature as exc:
        raise InvalidUpdateSignatureError("update manifest signature verification failed") from exc


def b64_encode(data: bytes) -> str:
    """Standard base64 (with padding) — the encoding manifests use."""
    return base64.b64encode(data).decode("ascii")


def b64_decode(data: str) -> bytes:
    try:
        return base64.b64decode(data, validate=True)
    except Exception as exc:  # noqa: BLE001 - any decode failure is invalid
        raise InvalidUpdateSignatureError(f"signature is not valid base64: {exc}") from exc
