"""VaultService: create/unlock/lock/change-password/reset, a generic
secrets store, and proxy-credential migration.

State machine
-------------
* **No vault** (no ``vault.json``): the app runs exactly as before —
  proxy credentials stay in ``profiles.json`` and a Settings warning
  says secrets are unprotected. The vault can be enabled later.
* **Vault exists, locked** (the normal state after an app restart):
  the in-memory key is gone, secrets cannot be read, launches that
  need vault credentials are refused, and the API answers 423 to every
  profile/secret operation except the vault status/unlock endpoints.
* **Vault exists, unlocked**: the key and the decrypted payload live
  in memory only. Locking zeroes the key and drops the payload.

The service is process-wide shared state: :meth:`shared` returns one
instance per data dir, so the desktop UI, the API routes/middleware
and the launcher all see the same lock state. Tests construct
``VaultService(store=VaultStore(tmp_path))`` directly instead.
"""

from __future__ import annotations

import base64
import dataclasses
import json
import pathlib
from typing import TYPE_CHECKING
from urllib.parse import quote

from ...core.config import DATA_DIR
from ...utils.proxy_parser import parse_proxy
from . import crypto
from .crypto import (
    ARGON2_MEMORY_COST_KIB,
    ARGON2_PARALLELISM,
    ARGON2_TIME_COST,
    derive_key,
    wipe,
)
from .store import VaultStore

if TYPE_CHECKING:
    from ...models.profile import Profile

MIN_PASSWORD_LENGTH = 8
ENVELOPE_VERSION = 1


class VaultError(Exception):
    """Base class for vault failures."""


class VaultLockedError(VaultError):
    """The vault exists but is locked; unlock it first."""


class VaultNotSetupError(VaultError):
    """No vault has been created yet."""


class VaultExistsError(VaultError):
    """A vault already exists; use change-password instead of create."""


class VaultPasswordError(VaultError):
    """Wrong master password, or a new password that is too short."""


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def _proxy_has_credentials(proxy_str: str | None) -> bool:
    cfg = parse_proxy(proxy_str or "")
    return bool(cfg and cfg.get("username") and cfg.get("password"))


class VaultService:
    """Owns vault state for one install. Construct once per process."""

    _SHARED: dict[str, VaultService] = {}

    def __init__(self, store: VaultStore | None = None) -> None:
        self._store = store or VaultStore()
        self._key: bytearray | None = None
        self._payload: dict | None = None
        self._kdf: dict | None = None

    # -- process-wide sharing --------------------------------------------
    @classmethod
    def shared(cls, data_dir: str | pathlib.Path | None = None) -> VaultService:
        """The one VaultService for *data_dir* (default DATA_DIR).

        The desktop app, the API routes/middleware and the launcher all
        go through this so a lock/unlock in one place is visible in the
        others immediately.
        """
        key = str(pathlib.Path(data_dir) if data_dir else pathlib.Path(DATA_DIR))
        instance = cls._SHARED.get(key)
        if instance is None:
            instance = cls(store=VaultStore(data_dir))
            cls._SHARED[key] = instance
        return instance

    # -- state ------------------------------------------------------------
    @property
    def exists(self) -> bool:
        return self._store.load_envelope() is not None

    @property
    def is_locked(self) -> bool:
        """True when a vault exists and no key is in memory."""
        return self.exists and self._key is None

    @property
    def is_unlocked(self) -> bool:
        return self._key is not None

    def status(self) -> dict:
        """Secret-free status. ``secrets_count`` is None while locked —
        the count itself is only knowable after decryption."""
        envelope = self._store.load_envelope()
        if envelope is None:
            return {
                "exists": False,
                "locked": False,
                "unlocked": False,
                "secrets_count": None,
                "proxy_profiles": [],
            }
        if self._key is None:
            # Profile names are not secrets (they are already in
            # profiles.json); the envelope lists them in plaintext so a
            # locked vault can still refuse launches that need it.
            return {
                "exists": True,
                "locked": True,
                "unlocked": False,
                "secrets_count": None,
                "proxy_profiles": sorted(envelope.get("proxy_profiles") or []),
            }
        payload = self._payload or {"secrets": {}, "proxy": {}}
        return {
            "exists": True,
            "locked": False,
            "unlocked": True,
            "secrets_count": len(payload.get("secrets") or {}),
            "proxy_profiles": sorted((payload.get("proxy") or {}).keys()),
        }

    # -- internals ---------------------------------------------------------
    def _require_unlocked(self) -> dict:
        if not self.exists:
            raise VaultNotSetupError("No vault has been created yet")
        if self._key is None or self._payload is None:
            raise VaultLockedError("Vault is locked")
        return self._payload

    def _wipe_key(self) -> None:
        wipe(self._key)
        self._key = None
        self._payload = None
        self._kdf = None

    def _decrypt_with(self, password: str, envelope: dict) -> tuple[bytearray, dict]:
        """Derive the key from *password* and decrypt the envelope.

        Raises VaultPasswordError on a wrong password (GCM tag mismatch)
        or a malformed envelope.
        """
        key: bytearray | None = None
        try:
            kdf = envelope["kdf"]
            salt = _unb64(kdf["salt"])
            key = derive_key(
                password,
                salt,
                time_cost=int(kdf["time_cost"]),
                memory_cost_kib=int(kdf["memory_cost_kib"]),
                parallelism=int(kdf["parallelism"]),
            )
            raw = crypto.decrypt(key, _unb64(envelope["nonce"]), _unb64(envelope["ciphertext"]))
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("payload is not an object")
        except Exception as exc:  # noqa: BLE001 - any failure means "wrong password or corrupt"
            if key is not None:
                wipe(key)
            raise VaultPasswordError("Wrong master password or corrupt vault") from exc
        assert key is not None
        return key, payload

    def _save(self) -> None:
        """Re-encrypt the in-memory payload with the in-memory key.

        A fresh nonce is used on every save, so the ciphertext changes
        even when the plaintext does not.
        """
        assert self._key is not None and self._payload is not None and self._kdf is not None
        raw = json.dumps(self._payload, sort_keys=True).encode("utf-8")
        nonce, ciphertext = crypto.encrypt(self._key, raw)
        envelope = {
            "version": ENVELOPE_VERSION,
            "kdf": self._kdf,
            "nonce": _b64(nonce),
            "ciphertext": _b64(ciphertext),
            "proxy_profiles": sorted((self._payload.get("proxy") or {}).keys()),
        }
        self._store.save_envelope(envelope)

    # -- lifecycle ---------------------------------------------------------
    def create(self, password: str) -> dict:
        """Create the vault with *password* and leave it unlocked.

        Raises VaultExistsError if a vault already exists (use
        change_password), VaultPasswordError if the password is too short.
        """
        if self.exists:
            raise VaultExistsError("A vault already exists")
        if len(password) < MIN_PASSWORD_LENGTH:
            raise VaultPasswordError(
                f"Master password must be at least {MIN_PASSWORD_LENGTH} characters"
            )
        salt = crypto.new_salt()
        self._kdf = {
            "type": "argon2id",
            "time_cost": ARGON2_TIME_COST,
            "memory_cost_kib": ARGON2_MEMORY_COST_KIB,
            "parallelism": ARGON2_PARALLELISM,
            "salt": _b64(salt),
        }
        self._key = derive_key(password, salt)
        self._payload = {"secrets": {}, "proxy": {}}
        self._save()
        return self.status()

    def unlock(self, password: str) -> dict:
        """Unlock with *password*; wrong password raises VaultPasswordError.

        A previous in-memory key is wiped first, so a failed unlock never
        leaves a stale key behind.
        """
        envelope = self._store.load_envelope()
        if envelope is None:
            raise VaultNotSetupError("No vault has been created yet")
        self._wipe_key()
        key, payload = self._decrypt_with(password, envelope)
        self._key = key
        self._payload = payload if isinstance(payload, dict) else {"secrets": {}, "proxy": {}}
        self._payload.setdefault("secrets", {})
        self._payload.setdefault("proxy", {})
        self._kdf = envelope["kdf"]
        return self.status()

    def lock(self) -> dict:
        """Wipe the in-memory key and drop the decrypted payload."""
        self._wipe_key()
        return self.status()

    def change_password(self, old_password: str, new_password: str) -> dict:
        """Re-encrypt everything under a new key derived from *new_password*.

        The old password must be correct (it is the proof of ownership);
        this works even while locked, and the vault ends up unlocked.
        """
        if len(new_password) < MIN_PASSWORD_LENGTH:
            raise VaultPasswordError(
                f"Master password must be at least {MIN_PASSWORD_LENGTH} characters"
            )
        envelope = self._store.load_envelope()
        if envelope is None:
            raise VaultNotSetupError("No vault has been created yet")
        self._wipe_key()
        old_key, payload = self._decrypt_with(old_password, envelope)
        wipe(old_key)
        salt = crypto.new_salt()
        self._kdf = {
            "type": "argon2id",
            "time_cost": ARGON2_TIME_COST,
            "memory_cost_kib": ARGON2_MEMORY_COST_KIB,
            "parallelism": ARGON2_PARALLELISM,
            "salt": _b64(salt),
        }
        self._key = derive_key(new_password, salt)
        self._payload = payload
        self._payload.setdefault("secrets", {})
        self._payload.setdefault("proxy", {})
        self._save()
        return self.status()

    def reset(self) -> dict:
        """Wipe the vault entirely: file, key and all stored secrets.

        Requires the vault to be unlocked — a forgotten password has no
        recovery by design (delete ``vault.json`` by hand to start over,
        which also destroys the stored secrets). No recovery, no backup.
        """
        if not self.exists:
            return self.status()
        if self._key is None:
            raise VaultLockedError("Unlock the vault before resetting it")
        self._wipe_key()
        self._store.delete()
        return self.status()

    # -- generic secrets ----------------------------------------------------
    def set_secret(self, key: str, value: str) -> None:
        """Store an arbitrary secret (extension/API secret) by *key*."""
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Secret key must be a non-empty string")
        if not isinstance(value, str):
            raise ValueError("Secret value must be a string")
        payload = self._require_unlocked()
        payload.setdefault("secrets", {})[key] = value
        self._save()

    def get_secret(self, key: str) -> str | None:
        payload = self._require_unlocked()
        return (payload.get("secrets") or {}).get(key)

    def delete_secret(self, key: str) -> bool:
        payload = self._require_unlocked()
        secrets = payload.setdefault("secrets", {})
        if key not in secrets:
            return False
        del secrets[key]
        self._save()
        return True

    def list_secret_keys(self) -> list[str]:
        payload = self._require_unlocked()
        return sorted((payload.get("secrets") or {}).keys())

    # -- proxy credentials ---------------------------------------------------
    def store_proxy_credentials(
        self, profile_name: str, proxy_str: str, *, save: bool = True
    ) -> str:
        """Move credentials out of *proxy_str* into the vault.

        Returns the proxy string the profile should keep:
        ``scheme://host:port`` with no credentials. When the vault is not
        set up, or the proxy carries no credentials, the input is
        returned unchanged. Raises VaultLockedError when a vault exists
        but is locked — credentials must never silently stay in
        ``profiles.json`` once a vault exists.
        """
        cfg = parse_proxy(proxy_str or "")
        if not cfg or not cfg.get("username") or not cfg.get("password"):
            return proxy_str
        if not self.exists:
            return proxy_str
        payload = self._require_unlocked()
        payload.setdefault("proxy", {})[profile_name] = {
            "username": cfg["username"],
            "password": cfg["password"],
        }
        if save:
            self._save()
        return cfg["server"]

    def get_proxy_credentials(self, profile_name: str) -> dict | None:
        """(username, password) for a profile, or None. Requires unlock."""
        payload = self._require_unlocked()
        creds = (payload.get("proxy") or {}).get(profile_name)
        return dict(creds) if isinstance(creds, dict) else None

    def has_proxy_credentials(self, profile_name: str) -> bool:
        """Whether the vault holds credentials for *profile_name*.

        Works while locked: the envelope lists profile names in
        plaintext (names are not secrets).
        """
        envelope = self._store.load_envelope()
        if envelope is None:
            return False
        return profile_name in (envelope.get("proxy_profiles") or [])

    def delete_proxy_credentials(self, profile_name: str, *, save: bool = True) -> bool:
        payload = self._require_unlocked()
        proxy = payload.setdefault("proxy", {})
        if profile_name not in proxy:
            return False
        del proxy[profile_name]
        if save:
            self._save()
        return True

    def rename_proxy_credentials(self, old_name: str, new_name: str, *, save: bool = True) -> bool:
        payload = self._require_unlocked()
        proxy = payload.setdefault("proxy", {})
        if old_name not in proxy or old_name == new_name:
            return False
        proxy[new_name] = proxy.pop(old_name)
        if save:
            self._save()
        return True

    def resolve_proxy(self, profile_name: str, stored_proxy: str | None) -> str:
        """The full proxy string for a launch: vault credentials (when
        unlocked) re-assembled onto the stored ``scheme://host:port``.

        Raises VaultLockedError while locked when this profile's
        credentials live in the vault (or the stored string still carries
        credentials). Profiles without credentials resolve unchanged.
        """
        stored = stored_proxy or ""
        if not self.exists:
            return stored
        if self._key is None:
            if self.has_proxy_credentials(profile_name) or _proxy_has_credentials(stored):
                raise VaultLockedError("Vault is locked — unlock it to launch this profile")
            return stored
        payload = self._payload or {}
        creds = (payload.get("proxy") or {}).get(profile_name)
        if not isinstance(creds, dict):
            return stored
        cfg = parse_proxy(stored)
        if cfg is None:
            return stored
        scheme, _, hostport = cfg["server"].partition("://")
        user = quote(str(creds.get("username", "")), safe="")
        password = quote(str(creds.get("password", "")), safe="")
        return f"{scheme}://{user}:{password}@{hostport}"

    def resolve_profile_for_launch(self, profile: Profile) -> Profile:
        """Copy of *profile* with the launch-time proxy resolved.

        Raises VaultLockedError when the vault is locked and this
        profile's proxy credentials live in it.
        """
        resolved = self.resolve_proxy(profile.name, profile.proxy)
        if resolved == (profile.proxy or ""):
            return profile
        return dataclasses.replace(profile, proxy=resolved or None)

    def migrate_profiles(self, profile_manager) -> dict:
        """Move proxy credentials out of every profile into the vault.

        Idempotent: profiles already migrated have no credentials left to
        move. Returns ``{"migrated": [names], "count": n}``; when there
        is no vault, or it is locked, nothing is moved.
        """
        if not self.exists or self._key is None:
            return {"migrated": [], "count": 0}
        migrated: list[str] = []
        changed = False
        for profile in list(profile_manager.profiles.values()):
            if not profile.proxy:
                continue
            stripped = self.store_proxy_credentials(profile.name, profile.proxy, save=False)
            if stripped != profile.proxy:
                profile.proxy = stripped or None
                migrated.append(profile.name)
                changed = True
        if migrated:
            self._save()
        if changed:
            profile_manager.save_profiles()
        return {"migrated": migrated, "count": len(migrated)}
