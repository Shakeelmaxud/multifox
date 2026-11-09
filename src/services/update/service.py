"""Signed auto-update: check, download, stage, install-on-restart.

Flow
----
1. **Check** (background thread on app launch, or the manual button):
   fetch the signed manifest from ``UPDATE_MANIFEST_URL`` (a GitHub
   Release asset, ``update-manifest.json``), verify its Ed25519 signature,
   compare versions. Offline is SILENT: the state becomes ``offline``,
   the event is only logged, and the app stays on its current version —
   no popup, no exception surfaced.
2. **Download** (background): the installer is streamed to
   ``DATA_DIR/updates/`` and its SHA-256 is checked against the manifest
   before anything is staged. The signature already covers the URL and the
   hash, so a tampered download fails the hash check even if the manifest
   itself was fine.
3. **Install on restart** (user-confirmed): the staged installer is
   launched detached and the app quits so the installer can replace the
   files. In development/source mode (not packaged) the install step is an
   explicit no-op with a clear message — it never pretends an install
   happened.

Nothing here touches the licence system: licence rules change server-side
instantly without an app update, and update checks never call the licence
server. The two Ed25519 keypairs are also separate (see ``keys.py``).

Packaged detection: the Windows .exe built by GitHub Actions is a frozen
(PyInstaller) build, so ``sys.frozen`` is set there and only there. In
dev/source mode ``sys.frozen`` is absent and install is a no-op.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import pathlib
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from ...core.config import APP_VERSION, DATA_DIR, UPDATE_MANIFEST_URL
from ...core.logging import get_logger
from ...core.strings import get_string
from .keys import UPDATE_PUBLIC_KEY_B64, InvalidUpdateSignatureError
from .manifest import (
    ManifestError,
    UpdateManifest,
    is_newer_version,
    parse_manifest,
    verify_manifest,
)

logger = get_logger("update")

MANIFEST_TIMEOUT_SECONDS = 15
DOWNLOAD_TIMEOUT_SECONDS = 120
# An installer bigger than this is refused, whatever the manifest says.
MAX_INSTALLER_BYTES = 500 * 1024 * 1024
STATE_FILE = "state.json"


class UpdateError(Exception):
    """An update step failed (download, staging, install)."""


def is_packaged() -> bool:
    """True only in the frozen Windows .exe (PyInstaller sets sys.frozen)."""
    return bool(getattr(sys, "frozen", False))


def _launch_installer(path: pathlib.Path) -> None:
    """Start the installer detached so it survives the app quitting."""
    if sys.platform == "win32":
        subprocess.Popen(
            [str(path)],
            close_fds=True,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    else:
        subprocess.Popen([str(path)], start_new_session=True, close_fds=True)


class UpdateService:
    """Process-wide auto-update state machine. Thread-safe."""

    def __init__(
        self,
        manifest_url: str | None = None,
        data_dir: str | pathlib.Path | None = None,
        public_key_b64: str | None = None,
        current_version: str | None = None,
        opener: Callable[..., Any] | None = None,
        launcher: Callable[[pathlib.Path], None] | None = None,
    ) -> None:
        self.manifest_url = manifest_url or UPDATE_MANIFEST_URL
        self.data_dir = pathlib.Path(data_dir) if data_dir else pathlib.Path(DATA_DIR)
        self.updates_dir = self.data_dir / "updates"
        self.state_path = self.updates_dir / STATE_FILE
        self.public_key_b64 = public_key_b64 or UPDATE_PUBLIC_KEY_B64
        self.current_version = current_version or APP_VERSION
        self._opener = opener or urllib.request.urlopen
        self._launcher = launcher or _launch_installer
        self._lock = threading.RLock()
        self._state: str = "idle"
        self._error: str | None = None
        self._available: UpdateManifest | None = None
        self._last_checked_at: str | None = None
        self._checking = False
        self._staged: dict[str, Any] | None = None
        self._restore_staged()

    # -- status ------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """Current update state for the API and the UI."""
        with self._lock:
            return {
                "current_version": self.current_version,
                "available_version": self._available.version if self._available else None,
                "state": self._state,
                "error": self._error,
                "last_checked_at": self._last_checked_at,
                "staged_version": self._staged["version"] if self._staged else None,
                "staged_path": self._staged["path"] if self._staged else None,
                "packaged": is_packaged(),
                "manifest_url": self.manifest_url,
            }

    # -- check ---------------------------------------------------------------

    def check(self) -> dict[str, Any]:
        """Fetch the manifest, verify it, compare versions. Never raises
        for network or manifest problems: offline becomes state ``offline``
        (logged only), a bad manifest becomes state ``error``."""
        with self._lock:
            if self._checking:
                return self.status()
            self._checking = True
            self._state = "checking"
            self._error = None
        try:
            raw = self._fetch_manifest()
            manifest = parse_manifest(raw)
            verify_manifest(manifest, self.public_key_b64)
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            # Offline (or the update server is unreachable): stay on the
            # current version SILENTLY — log only, no popup, no exception.
            logger.info("Update check offline (%s); staying on %s", exc, self.current_version)
            with self._lock:
                self._state = "offline"
                self._error = str(exc)
                self._last_checked_at = _now_iso()
            return self.status()
        except (ManifestError, InvalidUpdateSignatureError, ValueError) as exc:
            logger.warning("Update manifest rejected: %s", exc)
            with self._lock:
                self._state = "error"
                self._error = str(exc)
                self._last_checked_at = _now_iso()
            return self.status()
        finally:
            with self._lock:
                self._checking = False
        with self._lock:
            self._available = manifest
            self._last_checked_at = _now_iso()
            if is_newer_version(manifest.version, self.current_version):
                self._state = "available"
                logger.info(
                    "Update available: %s (current %s)",
                    manifest.version,
                    self.current_version,
                )
            else:
                self._state = "up_to_date"
            return self.status()

    def check_async(self) -> None:
        """Run :meth:`check` in a background daemon thread (app launch).

        Non-blocking: the UI never waits on the network. A second call
        while a check is already running is a no-op.
        """
        with self._lock:
            if self._checking:
                return
        thread = threading.Thread(target=self.check, name="multifox-update-check", daemon=True)
        thread.start()

    # -- download + stage ------------------------------------------------------

    def download(self) -> dict[str, Any]:
        """Download the available update, verify its SHA-256, stage it.

        Re-checks first when no verified manifest is held (e.g. after an
        app restart). Raises :class:`UpdateError` on any failure — the
        caller (API/UI) reports it; nothing half-downloaded is staged.
        """
        with self._lock:
            manifest = self._available
        if manifest is None:
            status = self.check()
            if status["state"] != "available":
                raise UpdateError(
                    get_string("update_no_update")
                    if status["state"] == "up_to_date"
                    else (status["error"] or get_string("update_no_update"))
                )
            with self._lock:
                manifest = self._available
        assert manifest is not None  # check() above guarantees it
        # The signature was verified at check time; verify again from the
        # held manifest so a download never trusts an unverified triple.
        try:
            verify_manifest(manifest, self.public_key_b64)
        except InvalidUpdateSignatureError as exc:
            raise UpdateError(str(exc)) from exc
        with self._lock:
            self._state = "downloading"
            self._error = None
        staged_path = self.updates_dir / _installer_filename(manifest)
        try:
            self.updates_dir.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            size = 0
            with (
                self._opener(manifest.url, timeout=DOWNLOAD_TIMEOUT_SECONDS) as resp,
                staged_path.open("wb") as out,
            ):
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_INSTALLER_BYTES:
                        raise UpdateError(
                            f"update installer exceeds the {MAX_INSTALLER_BYTES}-byte limit"
                        )
                    digest.update(chunk)
                    out.write(chunk)
            actual = digest.hexdigest()
            if actual != manifest.sha256:
                raise UpdateError(
                    "downloaded update failed the SHA-256 check "
                    f"(expected {manifest.sha256}, got {actual}); refusing to stage"
                )
        except UpdateError:
            with self._lock:
                self._state = "available"
            _remove_quietly(staged_path)
            raise
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            with self._lock:
                self._state = "available"
                self._error = str(exc)
            _remove_quietly(staged_path)
            raise UpdateError(f"could not download the update: {exc}") from exc
        staged = {
            "version": manifest.version,
            "url": manifest.url,
            "sha256": manifest.sha256,
            "signature": manifest.signature,
            "path": str(staged_path),
            "downloaded_at": _now_iso(),
        }
        self._save_staged(staged)
        with self._lock:
            self._staged = staged
            self._state = "staged"
        logger.info("Update %s staged at %s", manifest.version, staged_path)
        return self.status()

    # -- install on restart ----------------------------------------------------

    def prepare_install(self) -> dict[str, Any]:
        """Verify the staged installer and launch it (user-confirmed restart).

        Returns ``{"installed": True, ...}`` in the packaged app — the
        caller must quit the app right after so the installer can replace
        the files. In dev/source mode returns ``{"installed": False, ...}``
        with a clear message and launches nothing: the install step is an
        explicit no-op there, never a pretended install.
        """
        with self._lock:
            staged = self._staged
        if staged is None:
            raise UpdateError(get_string("update_no_update"))
        path = pathlib.Path(staged["path"])
        if not path.is_file():
            raise UpdateError(f"staged update is missing: {path}")
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(1024 * 256)
                if not chunk:
                    break
                digest.update(chunk)
        if digest.hexdigest() != staged["sha256"]:
            raise UpdateError("staged update failed the SHA-256 check; refusing to install")
        if not is_packaged():
            logger.info(
                "Install requested in dev mode — no-op (staged %s kept)",
                staged["version"],
            )
            return {
                "installed": False,
                "mode": "dev",
                "message": get_string("update_dev_noop"),
                "version": staged["version"],
            }
        self._launcher(path)
        logger.info("Installer launched for update %s", staged["version"])
        return {
            "installed": True,
            "mode": "packaged",
            "message": get_string("update_installing"),
            "version": staged["version"],
            "installer": str(path),
        }

    # -- internals ---------------------------------------------------------------

    def _fetch_manifest(self) -> bytes:
        with self._opener(self.manifest_url, timeout=MANIFEST_TIMEOUT_SECONDS) as resp:
            return resp.read()

    def _restore_staged(self) -> None:
        """A staged update survives an app restart: reload it if the file
        is still there and its hash still matches the recorded manifest."""
        try:
            staged = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(staged, dict):
            return
        path = pathlib.Path(str(staged.get("path", "")))
        if not path.is_file():
            return
        try:
            manifest = UpdateManifest(
                version=staged["version"],
                url=staged["url"],
                sha256=staged["sha256"],
                signature=staged["signature"],
            )
            verify_manifest(manifest, self.public_key_b64)
        except (KeyError, TypeError, InvalidUpdateSignatureError, ValueError):
            logger.warning("Staged update state is invalid; discarding it")
            _remove_quietly(self.state_path)
            return
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(1024 * 256)
                if not chunk:
                    break
                digest.update(chunk)
        if digest.hexdigest() != manifest.sha256:
            logger.warning("Staged update file failed the SHA-256 check; discarding it")
            _remove_quietly(self.state_path)
            _remove_quietly(path)
            return
        self._staged = {**staged, "path": str(path)}
        self._available = manifest
        self._state = "staged"

    def _save_staged(self, staged: dict[str, Any]) -> None:
        self.updates_dir.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps(staged, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )


def _installer_filename(manifest: UpdateManifest) -> str:
    """Safe staged filename from the manifest URL (basename only, .exe)."""
    name = pathlib.PurePosixPath(urlparse(manifest.url).path).name
    if not name or not name.lower().endswith(".exe"):
        name = f"MultiFox-{manifest.version}-setup.exe"
    return name


def _remove_quietly(path: pathlib.Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


__all__ = [
    "DOWNLOAD_TIMEOUT_SECONDS",
    "MANIFEST_TIMEOUT_SECONDS",
    "MAX_INSTALLER_BYTES",
    "UpdateError",
    "UpdateService",
    "is_packaged",
]
