"""The signed update manifest: format, parsing, version comparison.

Manifest format (JSON, published as the ``update-manifest.json`` asset of a
GitHub Release — see ``scripts/sign_update.py``)::

    {
      "version": "2.5.0",
      "url": "https://github.com/Shakeelmaxud/multifox/releases/download/v2.5.0/MultiFox-2.5.0-setup.exe",
      "sha256": "<hex SHA-256 of the .exe>",
      "signature": "<base64 Ed25519 signature>"
    }

The signature covers the canonical bytes of exactly these three fields::

    b"{version}\\n{sha256}\\n{url}"

UTF-8 encoded, fields in that order, joined by ``\\n``. The signing script
and the verifier both build those bytes with :func:`canonical_bytes`, so
they agree byte-for-byte by construction. Changing any of the three fields
— a different version, a tampered hash, a redirected download URL —
invalidates the signature, and the update is refused.

Version comparison uses :mod:`packaging.version` when it is installed
(it is a declared dependency); if it is ever missing, a small tuple
parser (``_fallback_parse``) is used instead, so comparison never depends
on hand-rolled string splitting. Invalid versions are rejected, never
treated as newer.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from .keys import InvalidUpdateSignatureError, b64_decode, verify_canonical

try:  # packaging is a declared dependency; the fallback is belt-and-braces.
    from packaging.version import InvalidVersion, Version
except ImportError:  # pragma: no cover - packaging is installed in practice
    Version = None  # type: ignore[assignment]
    InvalidVersion = ValueError  # type: ignore[assignment,misc]


class ManifestError(ValueError):
    """The manifest JSON is malformed or missing required fields."""


@dataclass(frozen=True)
class UpdateManifest:
    """A parsed, structurally valid release manifest (signature NOT checked)."""

    version: str
    url: str
    sha256: str
    signature: str

    def to_dict(self) -> dict[str, str]:
        return {
            "version": self.version,
            "url": self.url,
            "sha256": self.sha256,
            "signature": self.signature,
        }


def canonical_bytes(manifest: UpdateManifest) -> bytes:
    """The exact bytes the Ed25519 signature covers.

    ``version`` + newline + ``sha256`` + newline + ``url``, UTF-8. Both the
    signing script and the verifier use this function — never re-implement
    the join anywhere else.
    """
    return f"{manifest.version}\n{manifest.sha256}\n{manifest.url}".encode()


def parse_manifest(data: bytes | str) -> UpdateManifest:
    """Parse manifest JSON into an :class:`UpdateManifest`.

    Raises :class:`ManifestError` on bad JSON, a non-object, missing/empty
    fields, a non-hex SHA-256, or a non-HTTPS URL. The signature is NOT
    verified here — call :func:`verify_manifest` for that.
    """
    try:
        raw = json.loads(data)
    except (ValueError, TypeError) as exc:
        raise ManifestError(f"update manifest is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise ManifestError("update manifest must be a JSON object")
    for field in ("version", "url", "sha256", "signature"):
        value = raw.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ManifestError(f"update manifest is missing field: {field}")
    manifest = UpdateManifest(
        version=raw["version"].strip(),
        url=raw["url"].strip(),
        sha256=raw["sha256"].strip().lower(),
        signature=raw["signature"].strip(),
    )
    if not re.fullmatch(r"[0-9a-f]{64}", manifest.sha256):
        raise ManifestError("update manifest sha256 must be 64 hex characters")
    if not manifest.url.lower().startswith("https://"):
        raise ManifestError("update manifest url must use https")
    # The version must parse — an unparseable version is never "newer".
    try:
        parse_version(manifest.version)
    except ValueError as exc:
        raise ManifestError(f"update manifest has an invalid version: {exc}") from exc
    return manifest


def verify_manifest(manifest: UpdateManifest, public_key_b64: str | None = None) -> None:
    """Verify the manifest's Ed25519 signature.

    Raises :class:`InvalidUpdateSignatureError` when the signature is
    malformed or does not verify against the embedded update public key.
    """
    from .keys import UPDATE_PUBLIC_KEY_B64

    signature = b64_decode(manifest.signature)
    if len(signature) != 64:
        raise InvalidUpdateSignatureError("update signature must be 64 bytes")
    verify_canonical(
        canonical_bytes(manifest),
        signature,
        public_key_b64 or UPDATE_PUBLIC_KEY_B64,
    )


def _fallback_parse(version: str) -> tuple[int, ...]:
    """Minimal ``X.Y.Z`` parser used only when ``packaging`` is unavailable.

    Accepts dot-separated numbers with an optional ``-pre``/``+build``
    suffix (ignored for ordering); anything else raises ValueError.
    """
    match = re.fullmatch(r"(\d+(?:\.\d+)*)(?:[-+].*)?", version.strip())
    if not match:
        raise ValueError(f"invalid version: {version!r}")
    return tuple(int(p) for p in match.group(1).split("."))


def parse_version(version: str) -> Any:
    """Parse a version string; raises ValueError when it is invalid."""
    if Version is not None:
        try:
            return Version(version)
        except InvalidVersion as exc:
            raise ValueError(f"invalid version: {version!r}") from exc
    return _fallback_parse(version)


def compare_versions(candidate: str, current: str) -> int:
    """-1 if candidate < current, 0 if equal, +1 if candidate > current.

    Raises ValueError when either version string is invalid.
    """
    a, b = parse_version(candidate), parse_version(current)
    if Version is not None:
        return (a > b) - (a < b)
    # Fallback tuples compare element-wise; pad the shorter one with zeros.
    length = max(len(a), len(b))
    a_padded = a + (0,) * (length - len(a))
    b_padded = b + (0,) * (length - len(b))
    return (a_padded > b_padded) - (a_padded < b_padded)


def is_newer_version(candidate: str, current: str) -> bool:
    """True when `candidate` is a strictly newer release than `current`."""
    return compare_versions(candidate, current) > 0


__all__ = [
    "ManifestError",
    "UpdateManifest",
    "canonical_bytes",
    "compare_versions",
    "is_newer_version",
    "parse_manifest",
    "parse_version",
    "verify_manifest",
]
