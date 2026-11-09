"""On-disk licence state for one MultiFox install.

Two files, both under ``DATA_DIR`` (see ``src/core/config.py``):

* ``licence.json`` — the activated licence (key id, customer, plan, expiry,
  server status, last verified time). Written on activation and on every
  successful server check-in. Contains no key material and no profile data.
* ``install_id`` — a random UUID generated once per install. It is NEVER
  sent to the server raw; only its SHA-256 hash (``install_id_hash``) is
  sent, so the server can bind a key to one install without learning the
  raw install id.
* ``licence-ping.json`` — the timestamp of the last anonymous ``/v1/ping``
  (free installs only). Kept in its own file so a ping never touches the
  licence state, and so activating/deactivating a key never loses the
  ping throttle.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import pathlib
import uuid
from datetime import datetime, timezone

from ...core.config import DATA_DIR

LICENCE_FILE = "licence.json"
INSTALL_ID_FILE = "install_id"
PING_FILE = "licence-ping.json"


class LicenceStore:
    """Tiny JSON store for licence state + the per-install id."""

    def __init__(self, data_dir: str | pathlib.Path | None = None) -> None:
        self.data_dir = pathlib.Path(data_dir) if data_dir else pathlib.Path(DATA_DIR)
        self.licence_path = self.data_dir / LICENCE_FILE
        self.install_id_path = self.data_dir / INSTALL_ID_FILE
        self.ping_path = self.data_dir / PING_FILE

    # -- install id ------------------------------------------------------
    def get_install_id(self) -> str:
        """Return the stable per-install UUID, creating it on first use."""
        try:
            value = self.install_id_path.read_text(encoding="utf-8").strip()
            if value:
                uuid.UUID(value)  # validate shape; garbage -> regenerate
                return value
        except (OSError, ValueError):
            pass
        value = str(uuid.uuid4())
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.install_id_path.write_text(value + "\n", encoding="utf-8")
        return value

    def install_id_hash(self) -> str:
        """SHA-256 hex of the install id — the only form ever sent to a server."""
        return hashlib.sha256(self.get_install_id().encode("utf-8")).hexdigest()

    # -- licence state ---------------------------------------------------
    def load_state(self) -> dict | None:
        """Return the stored licence dict, or None if absent/corrupt."""
        try:
            state = json.loads(self.licence_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return state if isinstance(state, dict) else None

    def save_state(self, state: dict) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.licence_path.write_text(
            json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )

    def clear_state(self) -> None:
        with contextlib.suppress(OSError):
            self.licence_path.unlink()

    # -- anonymous ping throttle -----------------------------------------
    def get_last_ping_at(self) -> datetime | None:
        """When the last anonymous /v1/ping was sent, or None if never.

        A missing/corrupt file means "never pinged" — the next ping is
        due immediately. Never raises.
        """
        try:
            data = json.loads(self.ping_path.read_text(encoding="utf-8"))
            parsed = datetime.fromisoformat(data["last_ping_at"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed

    def set_last_ping_at(self, when: datetime) -> None:
        """Record a successful anonymous ping. Never raises."""
        try:
            current = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
            self.data_dir.mkdir(parents=True, exist_ok=True)
            self.ping_path.write_text(
                json.dumps({"last_ping_at": current.isoformat()}, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass
