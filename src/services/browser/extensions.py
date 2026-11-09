"""Per-profile browser extensions.

A profile can carry its own extensions, installed from a ``.crx`` file
(Chrome engine) or a ``.xpi`` file (Camoufox/Firefox engine). Each upload is
validated, unpacked under the profile's own directory, and recorded in a
small JSON store next to it. Extensions are applied at launch only — never
hot-patched into a running browser.

Layout inside a profile directory (``DATA_DIR/<profile>/``)::

    multifox-extensions/
        extensions.json          metadata store (id, name, version, enabled, ...)
        ext_<id>/                 unpacked extension (manifest.json at its root)
        ...

The folder is deliberately NOT called ``extensions``: a stock Firefox
profile keeps its own installed-addons database at
``<profile>/extensions/extensions.json``. Using ``multifox-extensions``
keeps MultiFox's store from ever colliding with the browser's own state.

Firefox / Camoufox: the runner passes the enabled, unpacked directories to
Camoufox's ``addons`` launch option (paths to extracted addons, per
https://camoufox.com/python/usage/ — "To load an .xpi file, rename it to
a .zip file, extract it, and pass the extracted folder"). Camoufox's build
is compiled with addon signing disabled for sideloaded addons
(``MOZ_REQUIRE_SIGNING`` unset, ``--with-unsigned-addon-scopes=app,system``,
``--allow-addon-sideload``), so an unsigned ``.xpi`` is expected to load
the same way a Mozilla-signed one does; the store still records whether
the uploaded ``.xpi`` carried a Mozilla signature (``META-INF/*.rsa``)
so the UI can say so. This has NOT been proven with a live browser launch
yet — that check is still open.

Chrome: the runner passes the enabled, unpacked directories as one
``--load-extension=<dir1>,<dir2>`` switch to ``launch_persistent_context``.
Chromium loads unpacked extensions from a persistent context; the pinned
fingerprint-chromium (148) is new-headless, which supports extensions.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import struct
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from src.core.config import DATA_DIR

# Unpacked extensions + metadata live here, inside the profile directory.
EXTENSIONS_DIR_NAME = "multifox-extensions"
METADATA_FILENAME = "extensions.json"

# Upload / archive guards (zip bombs, stray multi-hundred-MB files).
MAX_UPLOAD_BYTES = 64 * 1024 * 1024
MAX_EXTENSION_BYTES = 50 * 1024 * 1024
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_FILES = 2000

# A .crx starts with the Cr24 magic, then a versioned header.
_CRX_MAGIC = b"Cr24"
_CRX_VERSIONS = (2, 3)

# Profile engine ("camoufox" / "chrome") -> the extension kind it runs.
PROFILE_ENGINE_TO_EXTENSION_ENGINE = {"camoufox": "firefox", "chrome": "chrome"}


class ExtensionError(ValueError):
    """The uploaded file is not a usable extension, or the store is unusable."""


class ExtensionNotFoundError(ExtensionError):
    """No extension with that id is installed on the profile."""


@dataclass
class ExtensionRecord:
    """One installed extension, as stored in extensions.json."""

    id: str
    name: str
    version: str
    engine: str  # "chrome" (.crx) or "firefox" (.xpi)
    source_file: str = ""
    dir_name: str = ""
    description: str = ""
    enabled: bool = True
    # True when the uploaded file carried a Mozilla signature (an .xpi with
    # META-INF/*.rsa) or is a .crx (signed by construction).
    signed: bool = False
    # The id the extension itself declares, if any
    # (browser_specific_settings.gecko.id for Firefox; None for most .crx).
    manifest_id: str | None = None
    manifest_version: int | None = None
    installed_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ExtensionRecord:
        known = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in data.items() if k in known})

    def to_response(self) -> dict[str, Any]:
        return self.to_dict()


@dataclass
class ValidatedUpload:
    """What validation learned about an uploaded file, before it is stored."""

    engine: str  # "chrome" or "firefox"
    manifest: dict[str, Any]
    signed: bool
    manifest_id: str | None = None


# --- paths -----------------------------------------------------------------


def extensions_root(profile_dir: str | Path) -> Path:
    return Path(profile_dir) / EXTENSIONS_DIR_NAME


def metadata_path(profile_dir: str | Path) -> Path:
    return extensions_root(profile_dir) / METADATA_FILENAME


def resolve_profile_dir(name: str) -> Path:
    """The profile's data directory, resolved exactly like the runners do."""
    return Path(os.path.join(os.getcwd(), DATA_DIR, name))


# --- metadata store --------------------------------------------------------


def load_store(profile_dir: str | Path) -> list[ExtensionRecord]:
    """All installed extensions for a profile; [] when none are installed."""
    path = metadata_path(profile_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        raise ExtensionError(f"Extension metadata is unreadable: {e}") from e
    if not isinstance(raw, list):
        raise ExtensionError("Extension metadata is corrupt: expected a list")
    records = []
    for item in raw:
        if not isinstance(item, dict) or not item.get("id"):
            raise ExtensionError("Extension metadata is corrupt: bad record")
        records.append(ExtensionRecord.from_dict(item))
    return records


def save_store(profile_dir: str | Path, records: list[ExtensionRecord]) -> None:
    """Write the store atomically (tmp file + replace), like Preferences."""
    root = extensions_root(profile_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = metadata_path(profile_dir)
    tmp = path.with_name(METADATA_FILENAME + ".multifox-tmp")
    tmp.write_text(
        json.dumps([r.to_dict() for r in records], indent=2, sort_keys=True),
        encoding="utf-8",
    )
    tmp.replace(path)


def list_extensions(profile_dir: str | Path) -> list[ExtensionRecord]:
    return load_store(profile_dir)


def get_extension(profile_dir: str | Path, ext_id: str) -> ExtensionRecord:
    for record in load_store(profile_dir):
        if record.id == ext_id:
            return record
    raise ExtensionNotFoundError(f"No extension '{ext_id}' on this profile")


# --- validation ------------------------------------------------------------


def _manifest_from_zip(zf: zipfile.ZipFile) -> dict[str, Any]:
    try:
        raw = zf.read("manifest.json")
    except KeyError as e:
        raise ExtensionError("manifest.json is missing from the extension") from e
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise ExtensionError(f"manifest.json is not valid JSON: {e}") from e
    if not isinstance(manifest, dict):
        raise ExtensionError("manifest.json must be a JSON object")
    for key in ("name", "version"):
        value = manifest.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ExtensionError(f"manifest.json has no usable '{key}'")
    version = manifest.get("manifest_version")
    if version is not None and version not in (2, 3):
        raise ExtensionError(f"Unsupported manifest_version: {version!r}")
    return manifest


def _check_zip_members(zf: zipfile.ZipFile) -> None:
    """Reject traversal, symlinks and absurd archives before extracting."""
    names = zf.namelist()
    if len(names) > MAX_FILES:
        raise ExtensionError(f"Extension has too many files ({len(names)})")
    total = 0
    for info in zf.infolist():
        name = info.filename
        if not name or name.startswith("/") or "\\" in name:
            raise ExtensionError(f"Unsafe path in extension archive: {name!r}")
        parts = [p for p in name.split("/") if p not in ("", ".")]
        if any(p == ".." for p in parts):
            raise ExtensionError(f"Unsafe path in extension archive: {name!r}")
        # A symlink bit in the Unix mode: never follow one out of the dir.
        if (info.external_attr >> 16) & 0o120000:
            raise ExtensionError(f"Symlink in extension archive: {name!r}")
        total += info.file_size
        if info.file_size > MAX_FILE_BYTES:
            raise ExtensionError(f"File too large in extension archive: {name!r}")
    if total > MAX_EXTENSION_BYTES:
        raise ExtensionError("Extension archive is too large")


def _extract_zip(data: bytes, dest: Path) -> None:
    """Extract a validated zip payload under `dest` (fresh directory)."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            _check_zip_members(zf)
            for info in zf.infolist():
                if info.is_dir():
                    continue
                target = dest.joinpath(*[p for p in info.filename.split("/") if p not in ("", ".")])
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, target.open("wb") as out:
                    shutil.copyfileobj(src, out, length=1024 * 256)
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        raise


def _crx_zip_payload(data: bytes) -> bytes:
    """The zip inside a .crx file (Cr24 header), or an error."""
    if len(data) < 16 or data[:4] != _CRX_MAGIC:
        raise ExtensionError("Not a .crx file (missing Cr24 header)")
    (version,) = struct.unpack_from("<I", data, 4)
    if version == 2:
        key_len, sig_len = struct.unpack_from("<II", data, 8)
        offset = 16 + key_len + sig_len
    elif version == 3:
        (header_size,) = struct.unpack_from("<I", data, 8)
        offset = 12 + header_size
    else:
        raise ExtensionError(f"Unsupported .crx version: {version}")
    payload = data[offset:]
    if not payload.startswith(b"PK"):
        raise ExtensionError("The .crx file has no extension payload")
    return payload


def _xpi_signed(zf: zipfile.ZipFile) -> bool:
    """True when the .xpi carries a Mozilla signature (META-INF/*.rsa/.sf)."""
    return any(
        name.upper().startswith("META-INF/") and name.lower().endswith((".rsa", ".sf"))
        for name in zf.namelist()
    )


def _firefox_manifest_id(manifest: dict[str, Any]) -> str | None:
    for key in ("browser_specific_settings", "applications"):
        gecko = manifest.get(key)
        if not isinstance(gecko, dict):
            continue
        inner = gecko.get("gecko")
        if isinstance(inner, dict):
            ext_id = inner.get("id")
            if isinstance(ext_id, str) and ext_id.strip():
                return ext_id.strip()
    return None


def validate_upload(filename: str, data: bytes) -> ValidatedUpload:
    """Check an uploaded file and return what it is. Raises ExtensionError."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise ExtensionError("Extension file is too large")
    if not data:
        raise ExtensionError("Extension file is empty")
    suffix = Path(filename or "").suffix.lower()
    if suffix == ".crx":
        payload = _crx_zip_payload(data)
        try:
            with zipfile.ZipFile(io.BytesIO(payload)) as zf:
                _check_zip_members(zf)
                manifest = _manifest_from_zip(zf)
        except zipfile.BadZipFile as e:
            raise ExtensionError(f"The .crx payload is not a valid zip: {e}") from e
        # A .crx is a signed package by construction.
        return ValidatedUpload(engine="chrome", manifest=manifest, signed=True)
    if suffix == ".xpi":
        if data[:4] == _CRX_MAGIC:
            # A .crx is a zip with a header, so ZipFile would happily open
            # it; reject by magic so a misnamed file cannot slip through.
            raise ExtensionError("This looks like a .crx file, not an .xpi file")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                _check_zip_members(zf)
                manifest = _manifest_from_zip(zf)
                signed = _xpi_signed(zf)
        except zipfile.BadZipFile as e:
            raise ExtensionError(f"The .xpi file is not a valid zip: {e}") from e
        return ValidatedUpload(
            engine="firefox",
            manifest=manifest,
            signed=signed,
            manifest_id=_firefox_manifest_id(manifest),
        )
    raise ExtensionError("Extension must be a .crx (Chrome) or .xpi (Firefox) file")


def _resolve_localized_text(
    value: str,
    extracted_dir: Path,
    default_locale: str | None,
    fallback: str | None = None,
) -> str:
    """Resolve a ``__MSG_key__`` placeholder from the extension's _locales.

    Chrome extensions often localize their name/description
    (``"name": "__MSG_extName__"``) with the real text in
    ``_locales/<locale>/messages.json``. Without this, the API and
    extensions.json show the raw placeholder. Lookup order for the
    locale: ``default_locale`` as written, its language part
    (``en_US`` -> ``en``), then ``en``; then `fallback` (the preloaded
    entry name when installing from the bundle), then the raw value.
    Non-placeholders pass through untouched, and a missing key never
    raises — it falls back.
    """
    match = re.fullmatch(r"__MSG_([A-Za-z0-9_]+)__", value.strip())
    if not match:
        return value
    key = match.group(1)
    locales: list[str] = []
    for loc in (default_locale, (default_locale or "").split("_")[0].split("-")[0], "en"):
        if loc and loc not in locales:
            locales.append(loc)
    for loc in locales:
        try:
            raw = (extracted_dir / "_locales" / loc / "messages.json").read_text(encoding="utf-8")
            messages = json.loads(raw)
        except (OSError, ValueError):
            continue
        if not isinstance(messages, dict):
            continue
        entry = messages.get(key)
        if entry is None:
            entry = next(
                (v for k, v in messages.items() if k.lower() == key.lower()),
                None,
            )
        if (
            isinstance(entry, dict)
            and isinstance(entry.get("message"), str)
            and entry["message"].strip()
        ):
            return entry["message"]
    if fallback:
        return fallback
    return value


# --- install / manage --------------------------------------------------------


def _stable_id(name: str, version: str, source_file: str) -> str:
    digest = hashlib.sha1(f"{name}\0{version}\0{source_file}".encode()).hexdigest()
    return f"ext_{digest[:12]}"


def install_extension(
    profile_dir: str | Path,
    filename: str,
    data: bytes,
    engine: str | None = None,
    fallback_name: str | None = None,
    fallback_description: str | None = None,
) -> ExtensionRecord:
    """Validate, unpack and record an extension. Reinstalling the same file
    replaces its directory and keeps its previous enabled state.

    `engine` is the PROFILE engine ("camoufox" or "chrome"); a Camoufox
    profile takes .xpi files, a Chrome profile takes .crx files.
    `fallback_name` / `fallback_description` are used only when the
    manifest localizes that field (``__MSG_...__``) and no _locales entry
    resolves it — e.g. the preloaded entry's display name.
    """
    from datetime import datetime, timezone

    validated = validate_upload(filename, data)
    if engine is not None:
        expected = PROFILE_ENGINE_TO_EXTENSION_ENGINE.get(engine)
        if expected is None:
            raise ExtensionError(f"Unknown profile engine: {engine!r}")
        if validated.engine != expected:
            want = "an .xpi file" if expected == "firefox" else "a .crx file"
            raise ExtensionError(
                f"This profile runs the {engine} engine, so it needs {want}; "
                f"got a {validated.engine} extension"
            )
    manifest = validated.manifest
    # The stable id is built from the RAW manifest name on purpose: a
    # localized name resolves differently per locale, but a reinstall of
    # the same file must replace the same record.
    ext_id = _stable_id(manifest["name"], manifest["version"], Path(filename).name)
    root = extensions_root(profile_dir)
    dest = root / ext_id
    payload = data if validated.engine == "firefox" else _crx_zip_payload(data)
    _extract_zip(payload, dest)
    # Localized manifests (e.g. "name": "__MSG_extName__") resolve their
    # display text from the unpacked _locales; without this the record
    # and the API would show the raw placeholder.
    default_locale = (
        manifest.get("default_locale") if isinstance(manifest.get("default_locale"), str) else None
    )
    resolved_name = _resolve_localized_text(manifest["name"], dest, default_locale, fallback_name)
    raw_description = manifest.get("description", "")
    resolved_description = (
        _resolve_localized_text(raw_description, dest, default_locale, fallback_description)
        if isinstance(raw_description, str)
        else ""
    )
    records = load_store(profile_dir)
    previous = next((r for r in records if r.id == ext_id), None)
    record = ExtensionRecord(
        id=ext_id,
        name=resolved_name,
        version=manifest["version"],
        engine=validated.engine,
        source_file=Path(filename).name,
        dir_name=ext_id,
        description=resolved_description,
        enabled=previous.enabled if previous else True,
        signed=validated.signed,
        manifest_id=validated.manifest_id,
        manifest_version=manifest.get("manifest_version")
        if isinstance(manifest.get("manifest_version"), int)
        else None,
        installed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    records = [r for r in records if r.id != ext_id] + [record]
    save_store(profile_dir, records)
    return record


def set_enabled(profile_dir: str | Path, ext_id: str, enabled: bool) -> ExtensionRecord:
    records = load_store(profile_dir)
    for record in records:
        if record.id == ext_id:
            record.enabled = enabled
            save_store(profile_dir, records)
            return record
    raise ExtensionNotFoundError(f"No extension '{ext_id}' on this profile")


def remove_extension(profile_dir: str | Path, ext_id: str) -> None:
    records = load_store(profile_dir)
    kept = [r for r in records if r.id != ext_id]
    if len(kept) == len(records):
        raise ExtensionNotFoundError(f"No extension '{ext_id}' on this profile")
    target = extensions_root(profile_dir) / ext_id
    if target.exists():
        shutil.rmtree(target)
    save_store(profile_dir, kept)


# --- launch wiring -----------------------------------------------------------


def enabled_extension_dirs(profile_dir: str | Path, engine: str) -> list[str]:
    """Absolute paths of the enabled, unpacked extensions for `engine`.

    Raises ExtensionError when the metadata store is corrupt, so a runner
    can warn instead of launching with a half-known extension set.
    """
    dirs = []
    for record in load_store(profile_dir):
        if record.engine != engine or not record.enabled:
            continue
        path = extensions_root(profile_dir) / (record.dir_name or record.id)
        if path.is_dir() and (path / "manifest.json").is_file():
            dirs.append(str(path.resolve()))
    return dirs


def chrome_load_extension_arg(profile_dir: str | Path) -> str | None:
    """One --load-extension switch for the enabled Chrome extensions, or None."""
    dirs = enabled_extension_dirs(profile_dir, "chrome")
    if not dirs:
        return None
    return "--load-extension=" + ",".join(dirs)


def camoufox_addon_dirs(profile_dir: str | Path) -> list[str]:
    """Extracted addon directories for Camoufox's `addons` launch option."""
    return enabled_extension_dirs(profile_dir, "firefox")


# Re-exported for callers that only need the field names.
__all__ = [
    "EXTENSIONS_DIR_NAME",
    "METADATA_FILENAME",
    "MAX_EXTENSION_BYTES",
    "MAX_UPLOAD_BYTES",
    "ExtensionError",
    "ExtensionNotFoundError",
    "ExtensionRecord",
    "ValidatedUpload",
    "camoufox_addon_dirs",
    "chrome_load_extension_arg",
    "enabled_extension_dirs",
    "extensions_root",
    "get_extension",
    "install_extension",
    "_resolve_localized_text",
    "list_extensions",
    "load_store",
    "metadata_path",
    "remove_extension",
    "resolve_profile_dir",
    "save_store",
    "set_enabled",
    "validate_upload",
]
