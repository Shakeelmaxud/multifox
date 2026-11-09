"""Ed25519-signed MultiFox licence keys.

Key format
----------
``MF1-<base64url(payload)>.<base64url(signature)>``

where ``payload`` is canonical JSON (sorted keys, compact separators)::

    {"key_id": "<uuid>", "customer": "<name/email>", "plan": "pro",
     "expiry": "YYYY-MM-DD", "created": "YYYY-MM-DD"}

and ``signature`` is the Ed25519 signature of the canonical payload bytes.
The 64-byte signature makes keys unguessable; only the owner (holder of the
private key) can mint a valid key.

Owner setup
-----------
The owner generates their keypair ONCE with ``scripts/generate_licence_key.py``
(``init`` command). That script stores the private key OUTSIDE this repo and
prints the public key. The owner then replaces the ``PUBLIC_KEY_B64``
placeholder below with their real public key (base64 of the 32 raw public-key
bytes, as printed by the script) and ships the app. Until it is replaced,
no key can verify (the placeholder is 32 zero bytes, which is not a real
key), so the app stays on the free tier.

This module never touches the network and never stores anything: it only
mints (owner side, needs the private key) and verifies (app side, needs only
the public key in ``PUBLIC_KEY_B64``).
"""

from __future__ import annotations

import base64
import json
import uuid
from datetime import date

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

KEY_PREFIX = "MF1-"
PLAN_PRO = "pro"

# ---------------------------------------------------------------------------
# Real owner public key (generated 2026-11-09; private key held by the owner,
# never in this repo).
PUBLIC_KEY_B64 = "xhFEeYhGJzWIpdm/u/V8dfvUQmGyMZ8tidvjiRBi2yo="


class LicenceKeyError(ValueError):
    """Base class for licence-key problems."""


class InvalidKeyError(LicenceKeyError):
    """Malformed key, bad signature, wrong key, or missing/invalid fields."""


class ExpiredKeyError(LicenceKeyError):
    """Key is well formed and correctly signed, but past its expiry date."""


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _canonical(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def generate_keypair() -> tuple[bytes, str]:
    """Generate a fresh Ed25519 keypair.

    Returns ``(private_pem_bytes, public_b64)`` where ``public_b64`` is the
    standard-base64 encoding of the 32 raw public-key bytes — the value that
    goes into ``PUBLIC_KEY_B64`` above.
    """
    private = Ed25519PrivateKey.generate()
    private_pem = private.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    public_raw = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return private_pem, base64.b64encode(public_raw).decode("ascii")


def load_private_key(private_pem: bytes) -> Ed25519PrivateKey:
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    key = load_pem_private_key(private_pem, password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise InvalidKeyError("private key file is not an Ed25519 key")
    return key


def load_public_key(public_b64: str) -> Ed25519PublicKey:
    try:
        raw = base64.b64decode(public_b64, validate=True)
    except Exception as exc:  # noqa: BLE001 - any decode failure is an invalid key
        raise InvalidKeyError(f"public key is not valid base64: {exc}") from exc
    if len(raw) != 32:
        raise InvalidKeyError("public key must decode to exactly 32 bytes")
    return Ed25519PublicKey.from_public_bytes(raw)


def mint_key(
    private_key: Ed25519PrivateKey,
    customer: str,
    expiry: date,
    plan: str = PLAN_PRO,
    created: date | None = None,
    key_id: str | None = None,
) -> str:
    """Mint a signed licence key string. Owner side only (needs private key)."""
    if not customer or not customer.strip():
        raise ValueError("customer must be a non-empty name/email")
    if plan != PLAN_PRO:
        raise ValueError(f"unsupported plan: {plan!r}")
    payload = {
        "key_id": key_id or str(uuid.uuid4()),
        "customer": customer.strip(),
        "plan": plan,
        "expiry": expiry.isoformat(),
        "created": (created or date.today()).isoformat(),
    }
    payload_bytes = _canonical(payload)
    signature = private_key.sign(payload_bytes)
    return f"{KEY_PREFIX}{_b64url_encode(payload_bytes)}.{_b64url_encode(signature)}"


def parse_key(key: str) -> dict:
    """Split a key string and return its payload dict WITHOUT verifying it.

    Raises :class:`InvalidKeyError` if the format or JSON is malformed.
    Never trust the result until :func:`verify_key` has checked the signature.
    """
    if not isinstance(key, str) or not key.startswith(KEY_PREFIX):
        raise InvalidKeyError("key must start with 'MF1-'")
    body = key[len(KEY_PREFIX) :]
    parts = body.split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise InvalidKeyError("key must be 'MF1-<payload>.<signature>'")
    try:
        payload_bytes = _b64url_decode(parts[0])
        signature = _b64url_decode(parts[1])
    except Exception as exc:  # noqa: BLE001 - any decode failure is an invalid key
        raise InvalidKeyError(f"key is not valid base64url: {exc}") from exc
    if len(signature) != 64:
        raise InvalidKeyError("signature must be 64 bytes")
    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - any JSON failure is an invalid key
        raise InvalidKeyError(f"payload is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise InvalidKeyError("payload must be a JSON object")
    for field in ("key_id", "customer", "plan", "expiry", "created"):
        if field not in payload:
            raise InvalidKeyError(f"payload is missing field: {field}")
    return {"payload": payload, "payload_bytes": payload_bytes, "signature": signature}


def verify_key(
    key: str,
    public_key_b64: str = PUBLIC_KEY_B64,
    today: date | None = None,
) -> dict:
    """Verify a licence key string and return its payload dict.

    Checks, in order: format, Ed25519 signature against ``public_key_b64``,
    ``plan == "pro"``, and expiry (the expiry date is the last valid day).

    Raises :class:`InvalidKeyError` or :class:`ExpiredKeyError`.
    """
    parsed = parse_key(key)
    payload = parsed["payload"]
    public_key = load_public_key(public_key_b64)
    try:
        public_key.verify(parsed["signature"], parsed["payload_bytes"])
    except InvalidSignature as exc:
        raise InvalidKeyError("signature verification failed") from exc
    if payload["plan"] != PLAN_PRO:
        raise InvalidKeyError(f"unsupported plan: {payload['plan']!r}")
    try:
        expiry = date.fromisoformat(payload["expiry"])
        date.fromisoformat(payload["created"])
        uuid.UUID(str(payload["key_id"]))
    except (ValueError, TypeError, AttributeError) as exc:
        raise InvalidKeyError(f"payload has an invalid date/uuid field: {exc}") from exc
    today = today or date.today()
    if expiry < today:
        raise ExpiredKeyError(f"key expired on {expiry.isoformat()}")
    return payload


def days_left(payload: dict, today: date | None = None) -> int:
    """Whole days remaining until the payload's expiry date (0 on that day)."""
    return (date.fromisoformat(payload["expiry"]) - (today or date.today())).days
