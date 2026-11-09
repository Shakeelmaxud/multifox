"""On-disk vault envelope for one MultiFox install.

One file, ``vault.json`` under ``DATA_DIR`` (see ``src/core/config.py``).
It holds ONLY ciphertext plus the KDF parameters (salt, costs) and the
list of profile *names* that have proxy credentials in the vault. It
never contains a plaintext secret or the master password.
"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib

from ...core.config import DATA_DIR

VAULT_FILE = "vault.json"


class VaultStore:
    """Tiny JSON store for the vault envelope."""

    def __init__(self, data_dir: str | pathlib.Path | None = None) -> None:
        self.data_dir = pathlib.Path(data_dir) if data_dir else pathlib.Path(DATA_DIR)
        self.vault_path = self.data_dir / VAULT_FILE

    def load_envelope(self) -> dict | None:
        """Return the stored envelope dict, or None if absent/corrupt."""
        try:
            data = json.loads(self.vault_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def save_envelope(self, envelope: dict) -> None:
        """Atomic write: temp file then os.replace (same pattern as the
        profile manager — a crash mid-write never leaves a torn vault)."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.vault_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(envelope, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, self.vault_path)

    def delete(self) -> None:
        with contextlib.suppress(OSError):
            self.vault_path.unlink()
