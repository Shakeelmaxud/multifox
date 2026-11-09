"""MultiFox auto-update — signed GitHub Releases, installed on restart.

The update public key in ``keys.py`` is a SEPARATE Ed25519 keypair from the
licence keys. A manifest is only trusted when its signature verifies AND
the downloaded installer matches the manifest's SHA-256.
"""

from .keys import (
    UPDATE_PUBLIC_KEY_B64,
    InvalidUpdateSignatureError,
    UpdateKeyError,
    generate_keypair,
    load_private_key,
    load_public_key,
    sign_canonical,
    verify_canonical,
)
from .manifest import (
    ManifestError,
    UpdateManifest,
    canonical_bytes,
    compare_versions,
    is_newer_version,
    parse_manifest,
    parse_version,
    verify_manifest,
)
from .service import UpdateError, UpdateService, is_packaged

__all__ = [
    "UPDATE_PUBLIC_KEY_B64",
    "InvalidUpdateSignatureError",
    "ManifestError",
    "UpdateError",
    "UpdateKeyError",
    "UpdateManifest",
    "UpdateService",
    "canonical_bytes",
    "compare_versions",
    "generate_keypair",
    "is_newer_version",
    "is_packaged",
    "load_private_key",
    "load_public_key",
    "parse_manifest",
    "parse_version",
    "sign_canonical",
    "verify_canonical",
    "verify_manifest",
]
