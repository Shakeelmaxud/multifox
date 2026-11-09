"""Master-password vault: AES-256-GCM secrets encrypted under an
argon2id-derived key.

What lives here
---------------
* Proxy credentials (username/password) parsed out of profile proxy
  strings — the profile keeps only ``scheme://host:port`` in
  ``profiles.json``; the credentials live in the vault.
* A generic secrets store (``set/get/delete`` by key) for future use,
  e.g. extension or API secrets.

What does NOT live here
-----------------------
* Browser cookies. The browser profile directories already encrypt their
  own cookies (Camoufox/Firefox and Chromium both encrypt cookie stores
  at rest); moving cookie files into the vault would break the browsers
  and add nothing. The vault protects *credentials the app itself*
  stores in plaintext today — proxy passwords and API/extension secrets.
* The master password itself — it is never stored, only the argon2id
  salt and parameters. A forgotten master password means the secrets
  are unrecoverable by design; deleting ``vault.json`` starts over
  with an empty vault (and loses the stored secrets).

File format (``vault.json`` under ``DATA_DIR``)
----------------------------------------------
Only ciphertext plus the KDF parameters ever touch disk::

    {
      "version": 1,
      "kdf": {"type": "argon2id", "time_cost": 3,
              "memory_cost_kib": 65536, "parallelism": 4,
              "salt": "<base64>"},
      "nonce": "<base64>",
      "ciphertext": "<base64>",   # AES-256-GCM over the JSON payload
      "proxy_profiles": ["name", ...]  # profile NAMES only (no secrets);
                                       # lets a locked vault refuse launches
                                       # that need its credentials
    }

The decrypted payload is ``{"secrets": {...}, "proxy": {...}}`` and
exists only in memory while the vault is unlocked. The derived key is
kept as a ``bytearray`` and explicitly zeroed on lock; the master
password string is never retained.
"""

from .crypto import (
    ARGON2_MEMORY_COST_KIB,
    ARGON2_PARALLELISM,
    ARGON2_TIME_COST,
    derive_key,
    wipe,
)
from .service import (
    MIN_PASSWORD_LENGTH,
    VaultError,
    VaultExistsError,
    VaultLockedError,
    VaultNotSetupError,
    VaultPasswordError,
    VaultService,
)
from .store import VAULT_FILE, VaultStore

__all__ = [
    "ARGON2_MEMORY_COST_KIB",
    "ARGON2_PARALLELISM",
    "ARGON2_TIME_COST",
    "MIN_PASSWORD_LENGTH",
    "VAULT_FILE",
    "VaultError",
    "VaultExistsError",
    "VaultLockedError",
    "VaultNotSetupError",
    "VaultPasswordError",
    "VaultService",
    "VaultStore",
    "derive_key",
    "wipe",
]
