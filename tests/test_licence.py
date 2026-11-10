"""Unit tests for the MultiFox licence system (feature 7).

Covers: key generation + Ed25519 verification (valid, tampered payload,
wrong key), expiry (expired rejected, near-expiry status), the free-tier
limit (0/4/5/6 profiles, free vs pro), duplicate detection (same install
hash ok, different hash -> duplicated -> locked), offline grace (server
unreachable within 7 days keeps pro, after 7 days reverts to free),
revocation (server says revoked -> locked), the app's /licence API routes,
and the Node.js licence server via its own test script
(licensing-server/test-licence.js, run as a subprocess).

The licence server is Node.js + MySQL (see licensing-server/DEPLOY.md);
its HTTP behaviour is faked here with a callable using the same contract
({key, install_id_hash} -> {ok, status, expiry}, status active |
duplicated | revoked | expired | unknown), and exercised for real by
test-licence.js against an in-memory fake pool. No network is used.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.services.licence import keys as licence_keys
from src.services.licence.service import LicenceService
from src.services.licence.store import LicenceStore

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

NOW = datetime(2026, 11, 9, 12, 0, 0, tzinfo=timezone.utc)
TODAY = NOW.date()


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def keypair():
    private_pem, public_b64 = licence_keys.generate_keypair()
    return licence_keys.load_private_key(private_pem), public_b64


@pytest.fixture()
def store(tmp_path):
    return LicenceStore(data_dir=tmp_path)


@pytest.fixture()
def service(store, keypair):
    _, public_b64 = keypair
    return LicenceService(store=store, public_key_b64=public_b64, server_url="")


def mint(keypair, customer="Ayesha <ayesha@example.com>", expiry=None, **kwargs):
    private, _ = keypair
    return licence_keys.mint_key(
        private, customer, expiry or (TODAY + timedelta(days=365)), **kwargs
    )


def activate(service, key, now=NOW):
    return service.activate(key, now=now)


# ---------------------------------------------------------------------------
# key generation + signature verification
# ---------------------------------------------------------------------------
def test_valid_key_verifies(keypair):
    _, public_b64 = keypair
    key = mint(keypair)
    payload = licence_keys.verify_key(key, public_key_b64=public_b64, today=TODAY)
    assert payload["plan"] == "pro"
    assert payload["customer"] == "Ayesha <ayesha@example.com>"
    assert uuid.UUID(payload["key_id"])  # well-formed uuid
    assert licence_keys.days_left(payload, today=TODAY) == 365


def test_tampered_payload_rejected(keypair):
    _, public_b64 = keypair
    key = mint(keypair)
    payload_b64, signature_b64 = key[len("MF1-") :].split(".")
    tampered = (
        "MF1-" + ("A" if payload_b64[0] != "A" else "B") + payload_b64[1:] + "." + signature_b64
    )
    with pytest.raises(licence_keys.InvalidKeyError):
        licence_keys.verify_key(tampered, public_key_b64=public_b64, today=TODAY)


def test_tampered_signature_rejected(keypair):
    _, public_b64 = keypair
    key = mint(keypair)
    payload_b64, signature_b64 = key[len("MF1-") :].split(".")
    tampered = (
        "MF1-" + payload_b64 + "." + ("A" if signature_b64[0] != "A" else "B") + signature_b64[1:]
    )
    with pytest.raises(licence_keys.InvalidKeyError):
        licence_keys.verify_key(tampered, public_key_b64=public_b64, today=TODAY)


def test_wrong_public_key_rejected(keypair):
    _, other_public_b64 = licence_keys.generate_keypair()
    key = mint(keypair)
    with pytest.raises(licence_keys.InvalidKeyError):
        licence_keys.verify_key(key, public_key_b64=other_public_b64, today=TODAY)


def test_garbage_and_wrong_prefix_rejected(keypair):
    _, public_b64 = keypair
    for bad in ("", "not-a-key", "MF1-", "MF1-@@@.@@@", "MF2-abc.def"):
        with pytest.raises(licence_keys.InvalidKeyError):
            licence_keys.verify_key(bad, public_key_b64=public_b64, today=TODAY)


def test_placeholder_public_key_verifies_nothing(keypair):
    key = mint(keypair)
    with pytest.raises(licence_keys.InvalidKeyError):
        licence_keys.verify_key(key, today=TODAY)  # default = placeholder


# ---------------------------------------------------------------------------
# expiry
# ---------------------------------------------------------------------------
def test_expired_key_rejected_on_activate(service, keypair):
    key = mint(keypair, expiry=TODAY - timedelta(days=1))
    result = activate(service, key)
    assert result["ok"] is False
    assert result["error"] == "expired_key"
    assert service.status(NOW)["tier"] == "free"


def test_expired_key_raises_on_verify(keypair):
    _, public_b64 = keypair
    key = mint(keypair, expiry=TODAY - timedelta(days=1))
    with pytest.raises(licence_keys.ExpiredKeyError):
        licence_keys.verify_key(key, public_key_b64=public_b64, today=TODAY)


def test_key_valid_on_expiry_day(keypair):
    _, public_b64 = keypair
    key = mint(keypair, expiry=TODAY)
    payload = licence_keys.verify_key(key, public_key_b64=public_b64, today=TODAY)
    assert licence_keys.days_left(payload, today=TODAY) == 0


def test_near_expiry_status(service, keypair):
    key = mint(keypair, expiry=TODAY + timedelta(days=3))
    result = activate(service, key)
    assert result["ok"] is True
    status = service.status(NOW)
    assert status["tier"] == "pro"
    assert status["status"] == "pro"
    assert status["days_left"] == 3
    assert status["expiry"] == (TODAY + timedelta(days=3)).isoformat()


def test_pro_key_past_expiry_reverts_to_free(service, keypair):
    key = mint(keypair, expiry=TODAY + timedelta(days=2))
    assert activate(service, key)["ok"] is True
    assert service.status(NOW)["tier"] == "pro"
    later = NOW + timedelta(days=3)
    status = service.status(later)
    assert status["status"] == "expired"
    assert status["tier"] == "free"
    assert service.can_create_profile(5, now=later)[0] is False


# ---------------------------------------------------------------------------
# free-tier limit
# ---------------------------------------------------------------------------
def test_free_tier_limit_boundaries(service):
    assert service.can_create_profile(0) == (True, "")
    assert service.can_create_profile(4) == (True, "")
    allowed, reason = service.can_create_profile(5)
    assert allowed is False
    assert "5 profiles" in reason
    assert service.can_create_profile(6)[0] is False


def test_pro_tier_unlimited(service, keypair):
    key = mint(keypair)
    assert activate(service, key)["ok"] is True
    for count in (0, 4, 5, 6, 100):
        assert service.can_create_profile(count) == (True, "")


def test_deactivate_returns_to_free(service, keypair):
    key = mint(keypair)
    assert activate(service, key)["ok"] is True
    assert service.deactivate(NOW)["tier"] == "free"
    assert service.can_create_profile(5)[0] is False


# ---------------------------------------------------------------------------
# fake licence server (in-process, no network)
# ---------------------------------------------------------------------------
class FakeServer:
    """Minimal in-memory copy of the Node licence-server binding rules.

    Speaks the real server contract: {key, install_id_hash} ->
    {ok, status, expiry}, status active | duplicated | revoked |
    expired | unknown. `key` is the key_id UUID, as in server.js.
    """

    def __init__(self, mode="ok"):
        self.mode = mode  # "ok" | "unreachable" | "revoked"
        self.bindings: dict[str, str] = {}
        self.duplicated: set[str] = set()  # key_ids flagged shared, like the real server
        self.calls: list[dict] = []

    def __call__(self, url, payload, timeout):
        self.calls.append({"url": url, "payload": payload})
        if self.mode == "unreachable":
            raise ConnectionError("simulated network failure")
        key_id = payload["key"]
        install_hash = payload["install_id_hash"]
        if self.mode == "revoked":
            return {"ok": False, "status": "revoked", "duplicated": False, "expiry": None}
        if key_id in self.duplicated:
            return {"ok": False, "status": "duplicated", "duplicated": True, "expiry": None}
        bound = self.bindings.get(key_id)
        if bound is None:
            self.bindings[key_id] = install_hash
            return {"ok": True, "status": "active", "duplicated": False, "expiry": None}
        if bound == install_hash:
            return {"ok": True, "status": "active", "duplicated": False, "expiry": None}
        self.duplicated.add(key_id)
        return {"ok": False, "status": "duplicated", "duplicated": True, "expiry": None}


def _server_service(store, keypair, fake, url="https://licence.example.invalid"):
    _, public_b64 = keypair
    return LicenceService(store=store, public_key_b64=public_b64, server_url=url, http_post=fake)


def test_duplicate_detection_same_hash_ok(store, keypair):
    fake = FakeServer()
    svc = _server_service(store, keypair, fake)
    key = mint(keypair)
    assert activate(svc, key)["ok"] is True
    assert svc.status(NOW)["status"] == "pro"
    assert fake.calls[0]["payload"]["install_id_hash"] == store.install_id_hash()
    # Only the key_id + install hash + the two optional fields
    # (app_version/os, DEPLOY.md §11c) leave the machine — nothing else.
    assert set(fake.calls[0]["payload"]) == {
        "key",
        "install_id_hash",
        "app_version",
        "os",
    }
    result = svc.check_in(now=NOW + timedelta(hours=7), force=True)
    assert result["checked"] is True
    assert svc.status(NOW + timedelta(hours=7))["status"] == "pro"


def test_duplicate_detection_different_hash_locks(tmp_path, keypair):
    fake = FakeServer()
    key = mint(keypair)
    svc_a = _server_service(LicenceStore(tmp_path / "a"), keypair, fake)
    svc_b = _server_service(LicenceStore(tmp_path / "b"), keypair, fake)
    assert activate(svc_a, key)["ok"] is True
    # Second install activates the SAME key: the server sees a new hash.
    result_b = activate(svc_b, key)
    assert result_b["ok"] is False
    assert result_b["error"] == "duplicated"
    assert svc_b.status(NOW)["status"] == "locked"
    assert svc_b.status(NOW)["tier"] == "free"
    assert svc_b.can_create_profile(5)[0] is False
    # The first install learns about the duplication at its next check-in.
    result_a = svc_a.check_in(now=NOW + timedelta(hours=7), force=True)
    assert result_a["checked"] is True
    assert result_a["server"] == "duplicated"
    assert svc_a.status(NOW + timedelta(hours=7))["status"] == "locked"


def test_revocation_locks(tmp_path, keypair):
    fake = FakeServer()
    svc = _server_service(LicenceStore(tmp_path), keypair, fake)
    key = mint(keypair)
    assert activate(svc, key)["ok"] is True
    fake.mode = "revoked"
    result = svc.check_in(now=NOW + timedelta(hours=7), force=True)
    assert result["checked"] is True
    assert result["server"] == "revoked"
    status = svc.status(NOW + timedelta(hours=7))
    assert status["status"] == "locked"
    assert status["tier"] == "free"
    assert svc.can_create_profile(5)[0] is False


def test_check_in_throttled_by_interval(store, keypair):
    fake = FakeServer()
    svc = _server_service(store, keypair, fake)
    key = mint(keypair)
    assert activate(svc, key)["ok"] is True
    assert svc.check_in(now=NOW + timedelta(hours=1))["checked"] is False  # too soon
    assert svc.check_in(now=NOW + timedelta(hours=7))["checked"] is True


# ---------------------------------------------------------------------------
# offline grace
# ---------------------------------------------------------------------------
def test_offline_grace_within_7_days_keeps_pro(store, keypair):
    fake = FakeServer(mode="unreachable")
    svc = _server_service(store, keypair, fake)
    key = mint(keypair)
    result = activate(svc, key)
    assert result["ok"] is True
    assert result["server"] == "unreachable"
    for days in (0, 3, 6):
        assert svc.status(NOW + timedelta(days=days))["tier"] == "pro"
    # Failed check-ins during the outage do not lock anything.
    assert svc.check_in(now=NOW + timedelta(days=6), force=True)["checked"] is False
    assert svc.status(NOW + timedelta(days=6))["tier"] == "pro"


def test_offline_grace_expires_after_7_days(store, keypair):
    fake = FakeServer(mode="unreachable")
    svc = _server_service(store, keypair, fake)
    key = mint(keypair)
    assert activate(svc, key)["ok"] is True
    status = svc.status(NOW + timedelta(days=7, seconds=1))
    assert status["status"] == "grace_expired"
    assert status["tier"] == "free"
    assert svc.can_create_profile(5, now=NOW + timedelta(days=7, seconds=1))[0] is False
    # The server coming back recovers pro at the next successful check-in.
    fake.mode = "ok"
    assert svc.check_in(now=NOW + timedelta(days=8), force=True)["checked"] is True
    assert svc.status(NOW + timedelta(days=8))["tier"] == "pro"


def test_no_server_url_means_no_grace_clock(service, keypair):
    key = mint(keypair)
    assert activate(service, key)["ok"] is True
    # Local-signature-only mode: pro for the whole key lifetime, no server.
    assert service.status(NOW + timedelta(days=300))["tier"] == "pro"


# ---------------------------------------------------------------------------
# store
# ---------------------------------------------------------------------------
def test_install_id_stable_and_hashed(tmp_path):
    store = LicenceStore(tmp_path)
    first = store.get_install_id()
    assert store.get_install_id() == first
    assert uuid.UUID(first)
    import hashlib

    assert store.install_id_hash() == hashlib.sha256(first.encode()).hexdigest()
    # A fresh store on the same dir reuses the id; a new dir gets a new one.
    assert LicenceStore(tmp_path).get_install_id() == first
    assert LicenceStore(tmp_path / "other").get_install_id() != first


def test_store_roundtrip_and_corruption(tmp_path):
    store = LicenceStore(tmp_path)
    assert store.load_state() is None
    store.save_state({"key_id": "x", "status": "pro"})
    assert store.load_state()["key_id"] == "x"
    (tmp_path / "licence.json").write_text("{not json", encoding="utf-8")
    assert store.load_state() is None
    store.clear_state()
    assert not (tmp_path / "licence.json").exists()


# ---------------------------------------------------------------------------
# Node.js licence server (licensing-server/) — exercised via its own test
# script, which runs the real server.js against an in-memory fake pool
# (dummy key only, no MySQL, no network beyond loopback). The live-MySQL
# mode of that script is for the deploy host (see DEPLOY.md).
# ---------------------------------------------------------------------------
LICENSING_SERVER_DIR = REPO_ROOT.parent / "licensing-server"


def _require_licensing_server():
    # The server lives in a checkout NEXT TO this repo (foxprofile-build/),
    # not inside it — so on a plain CI checkout it is absent and these
    # integration tests must skip instead of failing.
    if not LICENSING_SERVER_DIR.is_dir():
        pytest.skip("licensing-server/ checkout not present next to the repo (CI)")


def test_node_licence_server_script():
    _require_licensing_server()
    result = subprocess.run(
        ["node", "test-licence.js"],
        cwd=str(LICENSING_SERVER_DIR),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "All licence checks PASSED" in result.stdout
    for expected in (
        "first activate binds and is active",
        "different-hash check-in -> duplicated",
        "revoke with admin secret",
        "burst past capacity -> 429s",
    ):
        assert expected in result.stdout


def test_node_admin_help():
    _require_licensing_server()
    result = subprocess.run(
        ["node", "admin.js", "--help"],
        cwd=str(LICENSING_SERVER_DIR),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0
    assert "node admin.js create --key <key-id>" in result.stdout


def test_node_server_files_present():
    # No FastAPI/SQLite server files may remain in the app repo.
    # (This check is repo-only, so it runs even where the server is absent.)
    assert not (REPO_ROOT / "licence-server").exists()
    _require_licensing_server()
    for name in (
        "server.js",
        "db.js",
        "env.js",
        "admin.js",
        "package.json",
        ".env.example",
        "licensing-server.service",
        "DEPLOY.md",
        "test-licence.js",
    ):
        assert (LICENSING_SERVER_DIR / name).is_file(), f"missing {name}"
    package = json.loads((LICENSING_SERVER_DIR / "package.json").read_text())
    assert list(package["dependencies"]) == ["mysql2"]
    assert "express" not in str(package).lower()


# ---------------------------------------------------------------------------
# app /licence API routes
# ---------------------------------------------------------------------------
@pytest.fixture()
def api_client(tmp_path, keypair):
    _, public_b64 = keypair
    service = LicenceService(store=LicenceStore(tmp_path), public_key_b64=public_b64, server_url="")
    import src.api.routes.licence as licence_route

    licence_route._service = service
    app = FastAPI()
    app.include_router(licence_route.router, prefix="/api/v1")
    with TestClient(app) as client:
        yield client, service
    licence_route._service = None


def test_api_routes(api_client, keypair):
    client, service = api_client
    resp = client.get("/api/v1/licence/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["tier"] == "free"
    assert body["free_profile_limit"] == 5
    # Bad key -> 400.
    assert client.post("/api/v1/licence/activate", json={"key": "garbage"}).status_code == 400
    # Good key -> pro.
    resp = client.post("/api/v1/licence/activate", json={"key": mint(keypair)})
    assert resp.status_code == 200
    assert resp.json()["status"]["tier"] == "pro"
    # days_left is computed by the API from the REAL current date, while the
    # key was minted for TODAY + 365 days (TODAY is a fixed test date), so
    # expect the value for today rather than a hard-coded 365.
    expected_days_left = (TODAY + timedelta(days=365) - date.today()).days
    assert resp.json()["status"]["days_left"] == expected_days_left
    assert service.status(NOW)["tier"] == "pro"
    # Deactivate -> free again.
    resp = client.post("/api/v1/licence/deactivate")
    assert resp.status_code == 200
    assert resp.json()["tier"] == "free"
