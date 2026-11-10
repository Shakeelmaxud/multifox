import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


def _env(key: str, default: str) -> str:
    """Read the MULTIFOX_<key> environment variable."""
    return os.getenv(f"MULTIFOX_{key}", default)


def _default_data_dir() -> str:
    """Stable per-user home for profiles, browser data and logs.

    The old CWD-relative defaults ("profiles.json", "camoufox_data",
    "logs") meant a user who ran the exe from inside the downloaded
    ZIP lost everything on close: Windows extracts a ZIP to a %TEMP%
    folder and wipes it. Anchor to the per-user app-data dir instead
    (%APPDATA%\\MultiFox on Windows, ~/.config/multifox elsewhere)
    so profiles survive closing the app, moving the exe, or deleting
    the download folder. The MULTIFOX_* env overrides still win
    (tests and power users rely on them).
    """
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return os.path.join(base, "MultiFox")
    return os.path.join(str(Path.home()), ".config", "multifox")


_DEFAULT_DIR = _default_data_dir()

PROFILES_FILE = _env("PROFILES_FILE", os.path.join(_DEFAULT_DIR, "profiles.json"))
DATA_DIR = _env("DATA_DIR", os.path.join(_DEFAULT_DIR, "camoufox_data"))
LOG_DIR = _env("LOG_DIR", os.path.join(_DEFAULT_DIR, "logs"))
LOG_LEVEL = _env("LOG_LEVEL", "INFO")
PROXY_CHECK_TIMEOUT = int(_env("PROXY_TIMEOUT", "10"))
LANGUAGE = _env("LANG", "en")

# Single source of truth for the app version (pyproject.toml must match).
# The update service compares this against the release manifest.
APP_VERSION = "2.4.0"

# Licence server base URL. Live since 2026-11-09 on the multifox-server VM
# (https://licensing.152-67-8-104.sslip.io, Let's Encrypt cert to 2027-02-07).
# Overridable per install with MULTIFOX_LICENCE_URL; set it to empty
# to disable server checks (local Ed25519 signature only).
LICENCE_URL = _env("LICENCE_URL", "https://licensing.152-67-8-104.sslip.io")

# Signed update manifest (JSON) served from the owner's own licensing
# server (https://licensing.152-67-8-104.sslip.io/download/) — the repo
# is private, so GitHub Releases no longer serve public downloads.
# The owner attaches update-manifest.json to every release; see
# src/services/update/ and scripts/sign_update.py. Overridable per install.
UPDATE_MANIFEST_URL = _env(
    "UPDATE_MANIFEST_URL",
    "https://licensing.152-67-8-104.sslip.io/download/update-manifest.json",
)

API_HOST = _env("API_HOST", "127.0.0.1")
API_PORT = int(_env("API_PORT", "8000"))

# Seconds the API waits for a launched browser to report ready or failed.
LAUNCH_WAIT_TIMEOUT = int(_env("LAUNCH_TIMEOUT", "90"))

FINGERPRINT_FILE = "fingerprint.json"


def _headless(value: str) -> bool | str:
    """'true'/'false', or 'virtual' (Linux: hidden Xvfb display, more stealthy)."""
    value = value.strip().lower()
    if value == "virtual":
        return "virtual"
    return value in ("1", "true", "yes")


# Browsers open hidden when true; server mode turns this on by default.
HEADLESS = _headless(_env("HEADLESS", "false"))

# Reopen the tabs a profile had open when it was last stopped.
RESTORE_TABS = _env("RESTORE_TABS", "true").strip().lower() in ("1", "true", "yes")

# Shared secret for the REST API, the web panel and the MCP server. Required
# whenever the API listens on anything other than the loopback interface.
API_TOKEN = _env("API_TOKEN", "")
