"""Preloaded extensions: the vetted bundle shipped with MultiFox.

The manifest ``src/assets/preloaded-extensions/preloaded.json`` lists every
extension MultiFox ships or knows about, with its licence, permissions and
official source. Three kinds of entry exist:

* ``bundled`` — the ``.crx``/``.xpi`` file ships in the repo under
  ``src/assets/preloaded-extensions/`` and installs straight from disk.
  Only extensions whose licence permits redistribution are bundled.
* ``fetchable`` (download-on-demand) — no file is shipped; at enable time
  the file is fetched from its official store URL, its SHA-256 is checked
  against the manifest, and it goes through the same validation as an
  upload. Only used for redistributable extensions too large to bundle
  (LocalCDN, 30 MB).
* store-link only (``bundled=False``, ``fetchable=False``) — MultiFox
  cannot ship or fetch the file (a licence that forbids redistribution,
  or a file the install guards reject), so the UI shows the official
  store link and the user installs it from the store themselves.

Every entry is opt-in: ``default_enabled`` is always ``False``. Installing
a preloaded extension reuses :func:`install_extension` from
:mod:`src.services.browser.extensions` — the same validation and unpack
path as an upload — so nothing here duplicates that logic.

The manifest is read fresh on every call (it is small); a corrupt or
policy-violating manifest raises :class:`PreloadedError` instead of
silently serving a partial list.
"""

from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .extensions import (
    MAX_UPLOAD_BYTES,
    PROFILE_ENGINE_TO_EXTENSION_ENGINE,
    ExtensionError,
    ExtensionRecord,
    install_extension,
    validate_upload,
)

# src/services/browser/preloaded.py -> parents[2] is src/.
PRELOADED_DIR = Path(__file__).resolve().parents[2] / "assets" / "preloaded-extensions"
MANIFEST_FILENAME = "preloaded.json"
FETCH_TIMEOUT_SECONDS = 120

# Only these hosts are ever fetched from at enable time. The manifest is
# part of the repo, but a tampered download_url must not turn the fetcher
# into an open downloader.
ALLOWED_DOWNLOAD_HOSTS = {
    "addons.mozilla.org",
    "update.googleapis.com",
    "clients2.google.com",
}


class PreloadedError(ExtensionError):
    """The preloaded manifest or a preloaded install is unusable."""


class PreloadedNotFoundError(PreloadedError):
    """No preloaded extension with that id exists."""


class PreloadedFetchError(PreloadedError):
    """The official store could not be reached, or the download failed a check."""


@dataclass
class PreloadedEntry:
    """One entry from preloaded.json."""

    id: str
    name: str
    version: str
    engine: str  # "chrome" (.crx) or "firefox" (.xpi)
    description: str = ""
    permissions: list[str] = field(default_factory=list)
    licence: str = ""
    source_url: str = ""
    download_url: str | None = None
    bundled: bool = False
    fetchable: bool = False
    file: str | None = None
    sha256: str | None = None
    size_bytes: int | None = None
    default_enabled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PreloadedEntry:
        known = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in data.items() if k in known})


# --- manifest --------------------------------------------------------------


def manifest_path() -> Path:
    return PRELOADED_DIR / MANIFEST_FILENAME


def _validate_entry(raw: Any, index: int) -> PreloadedEntry:
    if not isinstance(raw, dict):
        raise PreloadedError(f"Preloaded manifest entry {index} is not an object")
    entry = PreloadedEntry.from_dict(raw)
    for key in ("id", "name", "version", "licence", "source_url"):
        if not isinstance(getattr(entry, key), str) or not getattr(entry, key).strip():
            raise PreloadedError(f"Preloaded manifest entry {index} has no usable '{key}'")
    if entry.engine not in ("chrome", "firefox"):
        raise PreloadedError(
            f"Preloaded extension '{entry.id}' has unknown engine {entry.engine!r}"
        )
    if not isinstance(entry.permissions, list) or not all(
        isinstance(p, str) for p in entry.permissions
    ):
        raise PreloadedError(f"Preloaded extension '{entry.id}' has a bad 'permissions' list")
    if entry.default_enabled:
        # Opt-in only: a preloaded extension must never enable itself.
        raise PreloadedError(f"Preloaded extension '{entry.id}' must not default to enabled")
    if entry.bundled and not entry.file:
        raise PreloadedError(f"Bundled preloaded extension '{entry.id}' has no file")
    if entry.fetchable and not entry.download_url:
        raise PreloadedError(f"Download-on-demand extension '{entry.id}' has no download_url")
    if entry.fetchable and not entry.sha256:
        raise PreloadedError(f"Download-on-demand extension '{entry.id}' has no recorded SHA-256")
    if entry.download_url:
        host = urlparse(entry.download_url).hostname or ""
        if host not in ALLOWED_DOWNLOAD_HOSTS:
            raise PreloadedError(
                f"Preloaded extension '{entry.id}' has an untrusted download host: {host}"
            )
    return entry


def load_preloaded(manifest: str | Path | None = None) -> list[PreloadedEntry]:
    """All preloaded entries, in manifest order. Raises PreloadedError."""
    path = Path(manifest) if manifest is not None else manifest_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise PreloadedError(f"Preloaded manifest is missing: {path}") from e
    except (OSError, ValueError) as e:
        raise PreloadedError(f"Preloaded manifest is unreadable: {e}") from e
    if not isinstance(raw, dict) or not isinstance(raw.get("extensions"), list):
        raise PreloadedError(
            "Preloaded manifest is corrupt: expected an object with an 'extensions' list"
        )
    entries = [_validate_entry(item, i) for i, item in enumerate(raw["extensions"])]
    seen = set()
    for entry in entries:
        if entry.id in seen:
            raise PreloadedError(f"Duplicate preloaded extension id: {entry.id!r}")
        seen.add(entry.id)
    return entries


def list_preloaded(manifest: str | Path | None = None) -> list[PreloadedEntry]:
    return load_preloaded(manifest)


def get_preloaded(preloaded_id: str, manifest: str | Path | None = None) -> PreloadedEntry:
    for entry in load_preloaded(manifest):
        if entry.id == preloaded_id:
            return entry
    raise PreloadedNotFoundError(f"No preloaded extension '{preloaded_id}'")


# --- download-on-demand ------------------------------------------------------


def _check_sha256(entry: PreloadedEntry, data: bytes) -> None:
    if entry.sha256:
        actual = hashlib.sha256(data).hexdigest()
        if actual != entry.sha256.lower():
            raise PreloadedFetchError(
                f"Download of '{entry.name}' failed the SHA-256 check "
                f"(expected {entry.sha256}, got {actual}); refusing to install"
            )


def fetch_preloaded_bytes(
    entry: PreloadedEntry,
    opener: Callable[..., Any] | None = None,
) -> bytes:
    """Download a fetchable entry from its official URL and verify it.

    `opener` is an injectable ``urlopen`` (tests pass a fake); it must
    return a context manager whose ``read()`` yields the file bytes.
    Raises PreloadedFetchError on any network, size, hash or validation
    failure. Never fetches from a host outside ALLOWED_DOWNLOAD_HOSTS.
    """
    if not entry.fetchable or not entry.download_url:
        raise PreloadedError(
            f"Preloaded extension '{entry.name}' cannot be fetched — "
            f"install it from the store: {entry.source_url}"
        )
    host = urlparse(entry.download_url).hostname or ""
    if host not in ALLOWED_DOWNLOAD_HOSTS:
        raise PreloadedFetchError(f"Refusing to fetch '{entry.name}' from untrusted host: {host}")
    filename = Path(urlparse(entry.download_url).path).name or (
        f"{entry.id}.{'crx' if entry.engine == 'chrome' else 'xpi'}"
    )
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(entry.download_url, timeout=FETCH_TIMEOUT_SECONDS) as resp:
            data = bytearray()
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                data += chunk
                if len(data) > MAX_UPLOAD_BYTES:
                    raise PreloadedFetchError(
                        f"Download of '{entry.name}' exceeds the {MAX_UPLOAD_BYTES}-byte limit"
                    )
    except PreloadedFetchError:
        raise
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise PreloadedFetchError(
            f"Could not download '{entry.name}' from the official store: {e}"
        ) from e
    _check_sha256(entry, bytes(data))
    try:
        validated = validate_upload(filename, bytes(data))
    except ExtensionError as e:
        raise PreloadedFetchError(f"Downloaded '{entry.name}' failed validation: {e}") from e
    if validated.engine != entry.engine:
        raise PreloadedFetchError(
            f"Downloaded '{entry.name}' is a {validated.engine} extension, "
            f"but the manifest says {entry.engine}"
        )
    return bytes(data)


# --- install -----------------------------------------------------------------


def install_preloaded(
    profile_dir: str | Path,
    preloaded_id: str,
    profile_engine: str | None = None,
    manifest: str | Path | None = None,
    opener: Callable[..., Any] | None = None,
) -> ExtensionRecord:
    """Install a preloaded extension into a profile.

    `profile_engine` is the PROFILE engine ("camoufox" or "chrome"); when
    given, the entry must match it. Bundled entries install from the
    shipped file (SHA-256 checked against the manifest); fetchable entries
    are downloaded from the official store first. Store-link-only entries
    raise PreloadedError with the store URL. Reuses install_extension, so
    the validation/unpack/store path is exactly the upload path.
    """
    entry = get_preloaded(preloaded_id, manifest)
    if profile_engine is not None:
        expected = PROFILE_ENGINE_TO_EXTENSION_ENGINE.get(profile_engine)
        if expected is None:
            raise PreloadedError(f"Unknown profile engine: {profile_engine!r}")
        if entry.engine != expected:
            # Name the ENTRY's engine, not the profile's: the message must
            # say what the extension is, e.g. a Firefox (.xpi) extension
            # being installed into a Chrome profile.
            kind = "a Firefox (.xpi)" if entry.engine == "firefox" else "a Chrome (.crx)"
            raise PreloadedError(
                f"Preloaded extension '{entry.name}' is {kind} extension, "
                f"but this profile runs the {profile_engine} engine"
            )
    if entry.bundled:
        if not entry.file:
            raise PreloadedError(f"Bundled extension '{entry.id}' has no file")
        path = PRELOADED_DIR / entry.file
        try:
            data = path.read_bytes()
        except OSError as e:
            raise PreloadedError(f"Bundled file for '{entry.name}' is missing: {e}") from e
        _check_sha256(entry, data)
        filename = entry.file
    elif entry.fetchable:
        data = fetch_preloaded_bytes(entry, opener=opener)
        filename = Path(urlparse(entry.download_url or "").path).name or (
            f"{entry.id}.{'crx' if entry.engine == 'chrome' else 'xpi'}"
        )
    else:
        raise PreloadedError(
            f"'{entry.name}' is not bundled and cannot be fetched — "
            f"install it from the official store: {entry.source_url}"
        )
    return install_extension(
        profile_dir,
        filename,
        data,
        engine=profile_engine,
        fallback_name=entry.name,
        fallback_description=entry.description or None,
    )


__all__ = [
    "ALLOWED_DOWNLOAD_HOSTS",
    "FETCH_TIMEOUT_SECONDS",
    "MANIFEST_FILENAME",
    "PRELOADED_DIR",
    "PreloadedEntry",
    "PreloadedError",
    "PreloadedFetchError",
    "PreloadedNotFoundError",
    "fetch_preloaded_bytes",
    "get_preloaded",
    "install_preloaded",
    "list_preloaded",
    "load_preloaded",
    "manifest_path",
]
