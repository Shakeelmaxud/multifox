import contextlib
import json
import os
import pathlib
import shutil
import threading
import time

from ...core.config import DATA_DIR, PROFILES_FILE
from ...core.logging import get_logger
from ...models.profile import (
    ENGINES,
    Profile,
    normalize_tags,
    validate_notes,
    validate_tags,
)
from ...services.licence import LicenceService
from ...services.vault.service import VaultLockedError
from ...utils.validation import (
    valid_or_none,
    validate_locale,
    validate_profile_name,
    validate_timezone,
)
from .transfer import export_to_zip, import_from_zip, read_profile_meta

logger = get_logger("profile.manager")


def _engine_or_default(value: object) -> str:
    return value if value in ENGINES else "camoufox"


def _replace(src: pathlib.Path, dst: pathlib.Path, attempts: int = 10) -> None:
    """os.replace, retried briefly: on Windows it fails with a sharing violation
    while another process (antivirus, indexer, a reader) has the target open."""
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.02 * (i + 1))


class ProfileManager:
    def __init__(
        self,
        licence_service: LicenceService | None = None,
        vault_service=None,
    ) -> None:
        self._lock = threading.RLock()
        self.profiles: dict[str, Profile] = {}
        # Licence enforcement lives here so every create path that goes
        # through this manager (API, desktop, MCP) hits the same limit.
        # No service attached (bare ProfileManager in tests and scripts)
        # means no enforcement; the Container always attaches one.
        # There is no import cycle: services.licence only imports core.
        self._licence_service = licence_service
        # Vault: when attached and unlocked, proxy credentials are moved
        # out of the stored proxy string into the vault at create/update
        # time (see _vault_strip). No service attached means credentials
        # stay in profiles.json, as before.
        self._vault_service = vault_service
        self._load_profiles()
        pathlib.Path(DATA_DIR).mkdir(exist_ok=True, parents=True)

    @property
    def vault_service(self):
        """The vault service moving proxy credentials out of profiles.json."""
        return self._vault_service

    @vault_service.setter
    def vault_service(self, service) -> None:
        self._vault_service = service

    def _vault_strip(self, name: str, proxy: str) -> str | None:
        """Move proxy credentials into the vault; return the stripped proxy.

        Returns None when the vault exists but is locked — the write is
        refused rather than leaving credentials in profiles.json.
        """
        vault = self._vault_service
        if vault is None or not proxy:
            return proxy
        try:
            return vault.store_proxy_credentials(name, proxy)
        except VaultLockedError:
            logger.warning("Cannot store proxy credentials for %s: vault is locked", name)
            return None

    @property
    def licence_service(self) -> LicenceService | None:
        """The licence service enforcing the free-tier profile limit, if any."""
        return self._licence_service

    @licence_service.setter
    def licence_service(self, service: LicenceService | None) -> None:
        self._licence_service = service

    def can_create_profile(self) -> tuple[bool, str]:
        """(allowed, reason) for creating one more profile under the licence.

        Free tier: at most FREE_PROFILE_LIMIT profiles; a valid, unexpired
        key means unlimited. No attached service means allowed.
        """
        if self._licence_service is None:
            return True, ""
        return self._licence_service.can_create_profile(len(self.profiles))

    def _find_by_casefold(self, name: str) -> str | None:
        """Return the existing profile key that case-folds to *name*, or None.

        Used to enforce case-insensitive uniqueness across all platforms so that
        a profiles.json exported on Linux (case-sensitive FS) can be imported on
        Windows/macOS (case-insensitive FS) without data-dir collisions.
        """
        lower = name.casefold()
        return next((k for k in self.profiles if k.casefold() == lower), None)

    def _data_path(self, name: str) -> str:
        return os.path.join(DATA_DIR, name)

    def _load_profiles(self) -> None:
        if pathlib.Path(PROFILES_FILE).exists():
            try:
                with pathlib.Path(PROFILES_FILE).open(encoding="utf-8") as f:
                    data = json.load(f)
                    for name, p_data in data.items():
                        if not validate_profile_name(name)[0] or p_data.get("name") != name:
                            logger.warning("Skipping profile with unsafe name: %r", name)
                            continue
                        clean_data = {
                            "name": p_data.get("name"),
                            "proxy": p_data.get("proxy"),
                            "os_type": p_data.get(
                                "os_type",
                                p_data.get("config", {}).get("os", "windows"),
                            ),
                            "timezone": valid_or_none(p_data.get("timezone"), validate_timezone),
                            "locale": valid_or_none(p_data.get("locale"), validate_locale),
                            "engine": _engine_or_default(p_data.get("engine")),
                            # Old profiles.json files predate notes/tags:
                            # missing fields load as the empty defaults.
                            "notes": p_data.get("notes")
                            if isinstance(p_data.get("notes"), str)
                            else "",
                            "tags": normalize_tags(p_data.get("tags")),
                        }
                        self.profiles[name] = Profile(**clean_data)
                logger.info("Loaded %d profiles", len(self.profiles))
            except Exception as e:
                logger.exception("Error loading profiles: %s", e)

    def save_profiles(self) -> None:
        """Atomic write: write to a temp file then os.replace."""
        path = pathlib.Path(PROFILES_FILE)
        tmp = path.with_suffix(".json.tmp")
        try:
            tmp.write_text(
                json.dumps(
                    {name: p.to_dict() for name, p in self.profiles.items()},
                    indent=4,
                ),
                encoding="utf-8",
            )
            _replace(tmp, path)
            logger.debug("Profiles saved")
        except Exception as e:
            logger.exception("Error saving profiles: %s", e)
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)

    def add_profile(
        self,
        name: str,
        proxy: str,
        os_type: str,
        timezone: str | None = None,
        locale: str | None = None,
        engine: str = "camoufox",
        notes: str = "",
        tags: list[str] | None = None,
    ) -> bool:
        with self._lock:
            if self._find_by_casefold(name) is not None:
                return False
            allowed, reason = self.can_create_profile()
            if not allowed:
                logger.warning("Cannot create profile %s: %s", name, reason)
                return False
            ok, msg = validate_notes(notes)
            if not ok:
                logger.warning("Cannot create profile %s: %s", name, msg)
                return False
            ok, msg = validate_tags(tags)
            if not ok:
                logger.warning("Cannot create profile %s: %s", name, msg)
                return False
            # Create directory before touching profiles.json so a mkdir failure
            # does not leave an entry with no data dir on disk.
            try:
                pathlib.Path(self._data_path(name)).mkdir(exist_ok=True, parents=True)
            except OSError as e:
                logger.warning("Could not create data dir for %s: %s", name, e)
                return False
            # Vault: credentials move out of the stored proxy string.
            proxy = self._vault_strip(name, proxy or "")
            if proxy is None:
                return False
            self.profiles[name] = Profile(
                name=name,
                proxy=proxy or None,
                os_type=os_type,
                timezone=timezone or None,
                locale=locale or None,
                engine=engine,
                notes=notes or "",
                tags=normalize_tags(tags),
            )
            self.save_profiles()
            logger.info("Created profile: %s", name)
            return True

    def update_profile(
        self,
        original_name: str,
        new_name: str,
        new_proxy: str,
        new_os: str,
        new_timezone: str | None = None,
        new_locale: str | None = None,
        new_notes: str | None = None,
        new_tags: list[str] | None = None,
    ) -> bool:
        """Replace every field; a None/empty timezone or locale means automatic.
        new_notes/new_tags of None keep the current values; pass "" / [] to clear."""
        with self._lock:
            if original_name not in self.profiles:
                return False

            if new_notes is not None:
                ok, msg = validate_notes(new_notes)
                if not ok:
                    logger.warning("Cannot update profile %s: %s", original_name, msg)
                    return False
            if new_tags is not None:
                ok, msg = validate_tags(new_tags)
                if not ok:
                    logger.warning("Cannot update profile %s: %s", original_name, msg)
                    return False

            if new_name != original_name:
                # Case-insensitive uniqueness: a case-only rename of the profile
                # itself is allowed; renaming to another profile's casefold is not.
                conflicting = self._find_by_casefold(new_name)
                if conflicting is not None and conflicting != original_name:
                    return False

            # Rename the data directory BEFORE mutating in-memory state so that
            # an OSError leaves memory and JSON untouched.
            if new_name != original_name:
                old_dir = pathlib.Path(self._data_path(original_name))
                new_dir = pathlib.Path(self._data_path(new_name))
                if old_dir.exists():
                    if new_dir.exists():
                        # On case-insensitive filesystems (Windows/macOS) a
                        # case-only rename sees the target as existing because
                        # both paths point to the same directory entry.  Allow
                        # the rename only in that situation.
                        try:
                            same = old_dir.samefile(new_dir)
                        except OSError:
                            same = False
                        if not same:
                            # Refuse: do NOT delete potential user data.
                            logger.warning(
                                "Cannot rename %s -> %s: target data dir already exists",
                                original_name,
                                new_name,
                            )
                            return False
                    try:
                        old_dir.rename(new_dir)
                    except OSError as e:
                        logger.warning("Could not rename data dir for %s: %s", original_name, e)
                        return False

            profile = self.profiles[original_name]
            profile.name = new_name
            # Vault: credentials move out of the stored proxy string, and a
            # rename carries the stored credentials to the new name. Strip
            # under the ORIGINAL name first; the rename below moves the
            # stored entry, so no orphaned credentials are left behind.
            stripped = self._vault_strip(original_name, new_proxy or "")
            if stripped is None:
                return False
            new_proxy = stripped
            if new_name != original_name and self._vault_service is not None:
                with contextlib.suppress(Exception):
                    self._vault_service.rename_proxy_credentials(original_name, new_name)
            profile.proxy = new_proxy or None
            profile.os_type = new_os
            profile.timezone = new_timezone or None
            profile.locale = new_locale or None
            if new_notes is not None:
                profile.notes = new_notes
            if new_tags is not None:
                profile.tags = normalize_tags(new_tags)

            if new_name != original_name:
                del self.profiles[original_name]
                self.profiles[new_name] = profile

            self.save_profiles()
            logger.info("Updated profile: %s -> %s", original_name, new_name)
            return True

    def delete_profile(self, name: str) -> bool:
        with self._lock:
            if name not in self.profiles:
                return False
            del self.profiles[name]
            self.save_profiles()
            # Vault: drop the deleted profile's stored credentials. A locked
            # vault refuses (delete is blocked upstream while locked anyway).
            if self._vault_service is not None:
                with contextlib.suppress(Exception):
                    self._vault_service.delete_proxy_credentials(name)
            # Inside the lock: a profile re-created under the same (or, on a
            # case-insensitive file system, a case-variant) name must not have
            # its fresh data dir removed by this delete.
            shutil.rmtree(self._data_path(name), ignore_errors=True)
        logger.info("Deleted profile: %s", name)
        return True

    def list_profiles(self) -> list[Profile]:
        with self._lock:
            return list(self.profiles.values())

    def find_by_tag(self, tag: str) -> list[Profile]:
        """Profiles carrying *tag* (case-insensitive, surrounding spaces ignored)."""
        return self.search(tag=tag)

    def search(
        self,
        tag: str | None = None,
        query: str | None = None,
    ) -> list[Profile]:
        """Profiles matching every supplied filter, in creation order.

        tag: exact tag match (case-insensitive). query: case-insensitive
        substring match against the name, the notes, and the tags.
        With neither filter, this is list_profiles()."""
        needle_tag = tag.strip().lower() if isinstance(tag, str) else ""
        needle_q = query.strip().lower() if isinstance(query, str) else ""
        with self._lock:
            out = []
            for profile in self.profiles.values():
                if needle_tag and needle_tag not in profile.tags:
                    continue
                if needle_q and not (
                    needle_q in profile.name.lower()
                    or needle_q in profile.notes.lower()
                    or any(needle_q in t for t in profile.tags)
                ):
                    continue
                out.append(profile)
            return out

    def export_profile(
        self,
        name: str,
        export_path: str,
        include_data: bool = True,
    ) -> tuple[bool, str]:
        with self._lock:
            if name not in self.profiles:
                return False, "Profile not found"
            profile = self.profiles[name]
            data_path = self._data_path(name)
        return export_to_zip(profile, data_path, export_path, include_data)

    def import_profile(
        self,
        zip_path: str,
        overwrite: bool = False,
    ) -> tuple[bool, str]:
        # Decide before extracting: an archive must not write into an existing
        # profile's data unless overwriting, and an overwrite that changes the
        # engine starts from an empty directory (the engines' data do not mix).
        meta = read_profile_meta(zip_path) or {}
        name = meta.get("name")
        with self._lock:
            # Case-insensitive collision check: find any existing profile whose
            # name casefolds to the imported name so the check is consistent on
            # all platforms (Windows/macOS case-insensitive FS, Linux sensitive).
            existing_key = self._find_by_casefold(name) if name else None
            if existing_key is not None:
                if not overwrite:
                    return False, f"Profile '{name}' already exists"
                if (meta.get("engine") or "camoufox") != self.profiles[existing_key].engine:
                    shutil.rmtree(self._data_path(existing_key), ignore_errors=True)
            else:
                # A new profile (not an overwrite): the free-tier limit
                # applies exactly as in add_profile — checked BEFORE
                # extracting so a rejected import writes nothing to disk.
                # The reason is the same string add_profile / the API
                # create path return, so desktop + panel show the same
                # "free tier limit" message and offer activation.
                allowed, reason = self.can_create_profile()
                if not allowed:
                    logger.warning("Cannot import profile %s: %s", name, reason)
                    return False, reason

            success, result = import_from_zip(zip_path, DATA_DIR)
            if not success:
                return False, result

            profile = result

            # An overwrite under a different case replaces the old entry rather
            # than leaving two names for one data directory.
            if existing_key is not None and existing_key != profile.name:
                old_dir = pathlib.Path(self._data_path(existing_key))
                new_dir = pathlib.Path(self._data_path(profile.name))
                if old_dir.exists() and not (new_dir.exists() and old_dir.samefile(new_dir)):
                    shutil.rmtree(old_dir, ignore_errors=True)
                del self.profiles[existing_key]
            self.profiles[profile.name] = profile
            # Vault: an imported profile may carry proxy credentials in its
            # proxy string; move them into the vault like any other write.
            if self._vault_service is not None and profile.proxy:
                stripped = self._vault_strip(profile.name, profile.proxy)
                if stripped is not None and stripped != profile.proxy:
                    profile.proxy = stripped or None
            self.save_profiles()
            logger.info("Registered imported profile: %s", profile.name)
            return True, profile.name
