"""Unit tests for the MultiFox licence client: anonymous ping, heartbeat,
check-in fields, and the free-tier import limit (licensing-server/DEPLOY.md
§11).

No network is used: the licence server is faked with a callable using the
same contract as server.js. Heartbeat timing uses short intervals in the
tests — never real sleeps of minutes.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import sys
import time
import zipfile
from datetime import datetime, timedelta, timezone

import pytest

from src.core.config import APP_VERSION
from src.services.licence import keys as licence_keys
from src.services.licence.service import (
    HEARTBEAT_INTERVAL_SECONDS,
    PING_INTERVAL_HOURS,
    LicenceService,
)
from src.services.licence.store import LicenceStore

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

NOW = datetime(2026, 11, 9, 12, 0, 0, tzinfo=timezone.utc)
TODAY = NOW.date()
SERVER_URL = "https://licence.example.invalid"


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def keypair():
    private_pem, public_b64 = licence_keys.generate_keypair()
    return licence_keys.load_private_key(private_pem), public_b64


@pytest.fixture()
def store(tmp_path):
    return LicenceStore(data_dir=tmp_path / "lic")


def mint(keypair, customer="Ayesha <ayesha@example.com>", expiry=None, **kwargs):
    private, _ = keypair
    return licence_keys.mint_key(
        private, customer, expiry or (TODAY + timedelta(days=365)), **kwargs
    )


class RecordingPost:
    """Fake licence server: records every call, answers per mode.

    mode "ok" answers active/free for every endpoint; "unreachable"
    raises ConnectionError; "boom" raises a generic Exception (a fake
    must not be able to crash the client by raising the "wrong" type).
    """

    def __init__(self, mode="ok"):
        self.mode = mode
        self.calls: list[dict] = []

    def __call__(self, url, payload, timeout):
        self.calls.append({"url": url, "payload": payload, "timeout": timeout})
        if self.mode == "unreachable":
            raise ConnectionError("simulated network failure")
        if self.mode == "boom":
            raise RuntimeError("simulated unexpected failure")
        if url.endswith("/v1/ping"):
            return {"ok": True, "status": "free"}
        if url.endswith("/v1/heartbeat"):
            return {"ok": True}
        return {"ok": True, "status": "active", "duplicated": False, "expiry": None}


def _service(store, keypair, fake, url=SERVER_URL):
    _, public_b64 = keypair
    return LicenceService(store=store, public_key_b64=public_b64, server_url=url, http_post=fake)


def _licensed_service(store, keypair, fake, url=SERVER_URL):
    """A service with a locally valid key activated (server faked active)."""
    svc = _service(store, keypair, fake, url=url)
    assert svc.activate(mint(keypair), now=NOW)["ok"] is True
    assert svc.status(NOW)["tier"] == "pro"
    return svc


# ---------------------------------------------------------------------------
# anonymous ping
# ---------------------------------------------------------------------------
def test_ping_payload_contains_only_allowed_fields(store, keypair):
    fake = RecordingPost()
    svc = _service(store, keypair, fake)
    result = svc.ping(now=NOW)
    assert result == {"pinged": True, "reason": "ok"}
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call["url"] == f"{SERVER_URL}/v1/ping"
    # ONLY these three fields ever leave the machine — no key, no profile
    # data, no personal data, no raw install id.
    assert set(call["payload"]) == {"install_id_hash", "app_version", "os"}
    assert call["payload"]["install_id_hash"] == store.install_id_hash()
    assert call["payload"]["app_version"] == APP_VERSION
    assert isinstance(call["payload"]["os"], str) and call["payload"]["os"]
    assert len(call["payload"]["os"]) <= 64


def test_ping_throttled_to_once_per_day(store, keypair):
    fake = RecordingPost()
    svc = _service(store, keypair, fake)
    assert svc.ping(now=NOW)["pinged"] is True
    assert svc.ping(now=NOW + timedelta(hours=1)) == {
        "pinged": False,
        "reason": "too_soon",
    }
    assert len(fake.calls) == 1
    # A forced ping goes through, and the 24h window restarts from it.
    assert svc.ping(now=NOW + timedelta(hours=1), force=True)["pinged"] is True
    assert len(fake.calls) == 2
    assert svc.ping(now=NOW + timedelta(hours=23))["reason"] == "too_soon"
    assert svc.ping(now=NOW + timedelta(hours=25))["pinged"] is True
    assert len(fake.calls) == 3


def test_ping_failure_never_raises_and_never_changes_state(store, keypair, tmp_path):
    for mode in ("unreachable", "boom"):
        fake = RecordingPost(mode=mode)
        svc = _service(store, keypair, fake)
        # No licence state exists before the ping...
        assert store.load_state() is None
        result = svc.ping(now=NOW)
        assert result == {"pinged": False, "reason": "unreachable"}
        # ...and none exists after it, the tier is untouched, and no
        # last-ping time was recorded (so the next ping is the retry).
        assert store.load_state() is None
        assert store.get_last_ping_at() is None
        assert svc.status(NOW)["tier"] == "free"
    # No server configured at all: ping is a silent no-op, never a raise.
    svc = LicenceService(store=store, server_url="")
    assert svc.ping(now=NOW) == {"pinged": False, "reason": "server_disabled"}


def test_ping_skipped_when_licensed(store, keypair):
    fake = RecordingPost()
    svc = _licensed_service(store, keypair, fake)
    calls_before = len(fake.calls)
    assert svc.ping(now=NOW) == {"pinged": False, "reason": "licensed"}
    # The heartbeat + check-in cover licensed installs; no free row is made.
    assert len(fake.calls) == calls_before


def test_last_ping_persists_in_store(tmp_path):
    store = LicenceStore(data_dir=tmp_path)
    assert store.get_last_ping_at() is None
    store.set_last_ping_at(NOW)
    assert LicenceStore(tmp_path).get_last_ping_at() == NOW
    # A corrupt ping file means "never pinged", never a crash.
    (tmp_path / "licence-ping.json").write_text("{not json", encoding="utf-8")
    assert LicenceStore(tmp_path).get_last_ping_at() is None


# ---------------------------------------------------------------------------
# heartbeat
# ---------------------------------------------------------------------------
def test_heartbeat_sends_key_only_when_licensed(store, keypair):
    # Free install: no "key" field at all.
    fake = RecordingPost()
    svc = _service(store, keypair, fake)
    assert svc.send_heartbeat() is True
    assert fake.calls[0]["url"] == f"{SERVER_URL}/v1/heartbeat"
    assert set(fake.calls[0]["payload"]) == {
        "install_id_hash",
        "app_version",
        "os",
    }
    assert "key" not in fake.calls[0]["payload"]

    # Licensed install: the key_id UUID — never the full MF1-... string.
    fake = RecordingPost()
    svc = _licensed_service(store, keypair, fake)
    assert svc.send_heartbeat() is True
    payload = fake.calls[-1]["payload"]
    assert payload["key"] == svc.status(NOW)["key_id"]
    assert set(payload) == {"install_id_hash", "app_version", "os", "key"}


def test_heartbeat_failure_never_raises_and_never_changes_state(store, keypair):
    fake = RecordingPost(mode="boom")
    svc = _licensed_service(store, keypair, RecordingPost())
    svc._http_post = fake  # swap in the failing transport post-activation
    before = (store.licence_path).read_bytes()
    assert svc.send_heartbeat() is False
    assert store.licence_path.read_bytes() == before
    assert svc.status(NOW)["tier"] == "pro"
    # No server configured: silent no-op.
    assert LicenceService(store=store, server_url="").send_heartbeat() is False


def test_heartbeat_loop_sends_repeatedly(store, keypair):
    fake = RecordingPost()
    svc = _service(store, keypair, fake)
    assert svc.start_heartbeat(interval_seconds=0.05) is True
    try:
        time.sleep(0.3)  # short interval in tests — never minutes
    finally:
        svc.stop_heartbeat()
    beats = [c for c in fake.calls if c["url"].endswith("/v1/heartbeat")]
    assert len(beats) >= 3  # immediate beat + repeats every 0.05s
    assert all(set(b["payload"]) <= {"install_id_hash", "app_version", "os", "key"} for b in beats)
    assert svc.is_heartbeat_running() is False


def test_heartbeat_start_stop_idempotent(store, keypair):
    fake = RecordingPost()
    svc = _service(store, keypair, fake)
    assert svc.start_heartbeat(interval_seconds=0.05) is True
    assert svc.is_heartbeat_running() is True
    # A second start while running is a no-op (no second loop/thread).
    assert svc.start_heartbeat(interval_seconds=0.05) is False
    assert svc.is_heartbeat_running() is True
    svc.stop_heartbeat()
    assert svc.is_heartbeat_running() is False
    svc.stop_heartbeat()  # stopping twice is safe
    assert svc.is_heartbeat_running() is False
    # And it can be started again after stopping.
    assert svc.start_heartbeat(interval_seconds=0.05) is True
    assert svc.is_heartbeat_running() is True
    svc.stop_heartbeat()
    assert svc.is_heartbeat_running() is False


def test_heartbeat_default_interval_is_five_minutes():
    assert HEARTBEAT_INTERVAL_SECONDS == 300
    assert PING_INTERVAL_HOURS == 24


# ---------------------------------------------------------------------------
# check-in fields
# ---------------------------------------------------------------------------
def test_checkin_payload_includes_app_version_and_os(store, keypair):
    fake = RecordingPost()
    svc = _service(store, keypair, fake)
    key = mint(keypair)
    assert svc.activate(key, now=NOW)["ok"] is True
    payload = fake.calls[0]["payload"]
    assert payload["app_version"] == APP_VERSION
    assert isinstance(payload["os"], str) and payload["os"]
    assert payload["key"] == svc.status(NOW)["key_id"]
    # The same payload shape is used by the periodic check-in.
    result = svc.check_in(now=NOW + timedelta(hours=7), force=True)
    assert result["checked"] is True
    assert fake.calls[-1]["payload"]["app_version"] == APP_VERSION
    assert fake.calls[-1]["payload"]["os"]


# ---------------------------------------------------------------------------
# free-tier import limit (single + bulk, free vs licensed)
# ---------------------------------------------------------------------------
def _archive(path, name):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("profile.json", json.dumps({"name": name, "os_type": "windows"}))
    return str(path)


@pytest.fixture()
def manager_in_tmp(tmp_path, monkeypatch):
    """ProfileManager whose DATA_DIR/PROFILES_FILE live in tmp_path."""
    data_dir = str(tmp_path / "camoufox_data")
    profiles_file = str(tmp_path / "profiles.json")
    monkeypatch.setenv("MULTIFOX_DATA_DIR", data_dir)
    monkeypatch.setenv("MULTIFOX_PROFILES_FILE", profiles_file)
    import src.core.config as cfg

    monkeypatch.setattr(cfg, "DATA_DIR", data_dir)
    monkeypatch.setattr(cfg, "PROFILES_FILE", profiles_file)
    import src.services.profile.manager as mgr_mod

    monkeypatch.setattr(mgr_mod, "DATA_DIR", data_dir)
    monkeypatch.setattr(mgr_mod, "PROFILES_FILE", profiles_file)
    return tmp_path


def _free_manager(tmp_path, keypair):
    from src.services.profile.manager import ProfileManager

    store = LicenceStore(data_dir=tmp_path / "lic")
    _, public_b64 = keypair
    svc = LicenceService(store=store, public_key_b64=public_b64, server_url="")
    return ProfileManager(licence_service=svc), svc


def _fill(pm, count):
    for i in range(count):
        assert pm.add_profile(f"p{i}", "", "windows") is True


def test_import_blocked_at_free_tier_limit_single(manager_in_tmp, keypair):
    tmp_path = manager_in_tmp
    pm, _svc = _free_manager(tmp_path, keypair)
    _fill(pm, 5)
    zip_path = _archive(tmp_path / "sixth.zip", "sixth")
    ok, reason = pm.import_profile(zip_path)
    assert ok is False
    # The SAME limit error the add-profile path returns.
    assert "5 profiles" in reason
    assert "Activate a Pro licence key" in reason
    assert len(pm.profiles) == 5
    assert "sixth" not in pm.profiles
    # Nothing was extracted for the rejected import.
    assert not (tmp_path / "camoufox_data" / "sixth").exists()


def test_import_bulk_blocked_at_free_tier_limit(manager_in_tmp, keypair):
    tmp_path = manager_in_tmp
    pm, _svc = _free_manager(tmp_path, keypair)
    _fill(pm, 4)
    # Desktop bulk import calls import_profile once per file.
    results = [pm.import_profile(_archive(tmp_path / f"bulk{i}.zip", f"bulk{i}")) for i in range(3)]
    assert results[0] == (True, "bulk0")  # 5th profile: allowed
    assert results[1][0] is False and "5 profiles" in results[1][1]
    assert results[2][0] is False and "5 profiles" in results[2][1]
    assert len(pm.profiles) == 5


def test_import_allowed_when_licensed(manager_in_tmp, keypair):
    tmp_path = manager_in_tmp
    pm, svc = _free_manager(tmp_path, keypair)
    assert svc.activate(mint(keypair), now=NOW)["ok"] is True
    _fill(pm, 5)
    ok, name = pm.import_profile(_archive(tmp_path / "sixth.zip", "sixth"))
    assert (ok, name) == (True, "sixth")
    # Bulk: every further import is allowed too.
    for i in range(3):
        ok, name = pm.import_profile(_archive(tmp_path / f"extra{i}.zip", f"extra{i}"))
        assert ok is True
    assert len(pm.profiles) == 9


def test_import_overwrite_at_limit_still_allowed(manager_in_tmp, keypair):
    tmp_path = manager_in_tmp
    pm, _svc = _free_manager(tmp_path, keypair)
    _fill(pm, 5)
    # Overwriting an existing profile adds no new profile: allowed.
    ok, name = pm.import_profile(_archive(tmp_path / "p0.zip", "p0"), overwrite=True)
    assert (ok, name) == (True, "p0")
    assert len(pm.profiles) == 5


# ---------------------------------------------------------------------------
# scripts/generate_licence_key.py --key-dir (same fix as sign_update.py)
# ---------------------------------------------------------------------------
def _load_key_script():
    path = REPO_ROOT / "scripts" / "generate_licence_key.py"
    spec = importlib.util.spec_from_file_location("generate_licence_key", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["generate_licence_key"] = module
    spec.loader.exec_module(module)
    return module


def test_key_dir_accepted_after_subcommand(tmp_path):
    """The documented form `init --key-dir <dir>` must parse.

    The latent bug: --key-dir lived only on the top-level parser, so
    `init --key-dir ...` died with "unrecognized arguments".
    """
    module = _load_key_script()
    key_dir = tmp_path / "owner"
    assert module.main(["init", "--key-dir", str(key_dir)]) == 0
    assert (key_dir / "private.pem").is_file()
    assert (key_dir / "public.txt").is_file()
    # mint --key-dir also parses (fails only on the missing keypair).
    assert module.main(["mint", "--customer", "Bob", "--key-dir", str(tmp_path / "empty")]) == 1
