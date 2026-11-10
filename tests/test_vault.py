"""Master-password vault (MultiFox feature).

Covers VaultService (create/unlock/lock/change-password/reset, generic
secrets, proxy migration), the launcher's locked-vault refusal and
credential re-assembly, the vault API routes, and the full-app 423
lock behaviour. No test ever writes the real DATA_DIR: every vault
lives under tmp_path.
"""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.models.profile import Profile
from src.services.browser import launcher as launcher_mod
from src.services.browser.launcher import BrowserLauncher
from src.services.vault import VaultService, VaultStore
from src.services.vault.service import (
    VaultExistsError,
    VaultLockedError,
    VaultNotSetupError,
    VaultPasswordError,
)

PW = "correct horse battery staple"
NEW_PW = "another correct horse password"
SECRET_KEY = "extension-api-token"
SECRET_VALUE = "sekrit-value-123"


@pytest.fixture()
def vault(tmp_path):
    return VaultService(store=VaultStore(tmp_path))


# ---------------------------------------------------------------------------
# Service: lifecycle
# ---------------------------------------------------------------------------


def test_create_unlock_and_status(vault):
    assert vault.status() == {
        "exists": False,
        "locked": False,
        "unlocked": False,
        "secrets_count": None,
        "proxy_profiles": [],
    }
    with pytest.raises(VaultNotSetupError):
        vault.unlock(PW)
    status = vault.create(PW)
    assert status["exists"] is True and status["unlocked"] is True
    assert vault.is_unlocked and not vault.is_locked
    assert vault.lock()["locked"] is True
    assert vault.is_locked
    assert vault.unlock(PW)["unlocked"] is True


def test_create_twice_and_short_password_rejected(vault):
    with pytest.raises(VaultPasswordError):
        vault.create("short")
    vault.create(PW)
    with pytest.raises(VaultExistsError):
        vault.create(NEW_PW)
    # The first vault is untouched by the failed second create.
    vault.lock()
    assert vault.unlock(PW)["unlocked"] is True


def test_wrong_password_rejected_and_key_wiped(vault):
    vault.create(PW)
    vault.lock()
    assert vault._key is None
    with pytest.raises(VaultPasswordError):
        vault.unlock("definitely the wrong password")
    # A failed unlock leaves no key behind.
    assert vault._key is None
    assert vault.is_locked
    assert vault.unlock(PW)["unlocked"] is True


def test_lock_wipes_in_memory_key(vault):
    vault.create(PW)
    vault.set_secret(SECRET_KEY, SECRET_VALUE)
    assert vault._key is not None
    assert vault._payload is not None
    vault.lock()
    assert vault._key is None
    assert vault._payload is None
    with pytest.raises(VaultLockedError):
        vault.get_secret(SECRET_KEY)
    with pytest.raises(VaultLockedError):
        vault.set_secret("x", "y")
    with pytest.raises(VaultLockedError):
        vault.list_secret_keys()


def test_vault_file_contains_no_plaintext(vault, tmp_path):
    vault.create(PW)
    vault.set_secret(SECRET_KEY, SECRET_VALUE)
    text = (tmp_path / "vault.json").read_text(encoding="utf-8")
    assert PW not in text
    assert SECRET_VALUE not in text
    assert SECRET_KEY not in text
    # ...but the crypto parameters and ciphertext are there.
    data = json.loads(text)
    assert data["kdf"]["type"] == "argon2id"
    assert data["kdf"]["memory_cost_kib"] == 65536
    assert data["ciphertext"]


def test_change_password_reencrypts(vault):
    vault.create(PW)
    vault.set_secret(SECRET_KEY, SECRET_VALUE)
    vault.change_password(PW, NEW_PW)
    assert vault.is_unlocked
    vault.lock()
    with pytest.raises(VaultPasswordError):
        vault.unlock(PW)
    assert vault.unlock(NEW_PW)["unlocked"] is True
    assert vault.get_secret(SECRET_KEY) == SECRET_VALUE


def test_change_password_works_while_locked(vault):
    vault.create(PW)
    vault.set_secret(SECRET_KEY, SECRET_VALUE)
    vault.lock()
    vault.change_password(PW, NEW_PW)
    assert vault.is_unlocked
    assert vault.get_secret(SECRET_KEY) == SECRET_VALUE
    with pytest.raises(VaultPasswordError):
        vault.change_password(PW, "yet another password here")


def test_reset_wipes_everything(vault, tmp_path):
    vault.create(PW)
    vault.set_secret(SECRET_KEY, SECRET_VALUE)
    vault.reset()
    assert not (tmp_path / "vault.json").exists()
    assert vault.status()["exists"] is False
    with pytest.raises(VaultNotSetupError):
        vault.get_secret(SECRET_KEY)
    # A fresh vault can be created after a reset.
    assert vault.create(NEW_PW)["unlocked"] is True
    assert vault.get_secret(SECRET_KEY) is None


def test_reset_while_locked_refused(vault):
    vault.create(PW)
    vault.lock()
    with pytest.raises(VaultLockedError):
        vault.reset()
    assert vault.exists


# ---------------------------------------------------------------------------
# Service: generic secrets
# ---------------------------------------------------------------------------


def test_generic_secrets_crud(vault):
    vault.create(PW)
    assert vault.list_secret_keys() == []
    assert vault.get_secret("missing") is None
    vault.set_secret("b", "2")
    vault.set_secret("a", "1")
    assert vault.list_secret_keys() == ["a", "b"]
    assert vault.get_secret("a") == "1"
    vault.set_secret("a", "updated")
    assert vault.get_secret("a") == "updated"
    assert vault.delete_secret("a") is True
    assert vault.delete_secret("a") is False
    assert vault.list_secret_keys() == ["b"]
    # Secrets survive a lock/unlock round-trip.
    vault.lock()
    vault.unlock(PW)
    assert vault.get_secret("b") == "2"


def test_secrets_require_a_vault(vault):
    with pytest.raises(VaultNotSetupError):
        vault.set_secret("k", "v")


# ---------------------------------------------------------------------------
# Proxy credentials: migration + resolution
# ---------------------------------------------------------------------------


@pytest.fixture()
def manager_in_tmp(tmp_path, monkeypatch):
    """ProfileManager whose DATA_DIR and PROFILES_FILE live in tmp_path."""
    data_dir = str(tmp_path / "camoufox_data")
    profiles_file = str(tmp_path / "profiles.json")
    import src.core.config as cfg
    import src.services.profile.manager as mgr_mod

    monkeypatch.setattr(cfg, "DATA_DIR", data_dir)
    monkeypatch.setattr(cfg, "PROFILES_FILE", profiles_file)
    monkeypatch.setattr(mgr_mod, "DATA_DIR", data_dir)
    monkeypatch.setattr(mgr_mod, "PROFILES_FILE", profiles_file)
    from src.services.profile.manager import ProfileManager

    return ProfileManager(), tmp_path


def test_proxy_credentials_move_into_vault_on_create(manager_in_tmp, tmp_path):
    pm, _ = manager_in_tmp
    vault = VaultService(store=VaultStore(tmp_path))
    vault.create(PW)
    pm.vault_service = vault

    assert pm.add_profile("p1", "http://alice:s3cret-pw@10.0.0.1:8080", "windows")
    assert pm.add_profile("p2", "socks5://10.0.0.2:1080", "windows")
    raw = (tmp_path / "profiles.json").read_text(encoding="utf-8")
    assert "s3cret-pw" not in raw
    assert "alice" not in raw
    assert pm.profiles["p1"].proxy == "http://10.0.0.1:8080"
    assert pm.profiles["p2"].proxy == "socks5://10.0.0.2:1080"
    assert vault.get_proxy_credentials("p1") == {
        "username": "alice",
        "password": "s3cret-pw",
    }
    assert vault.resolve_proxy("p1", pm.profiles["p1"].proxy) == (
        "http://alice:s3cret-pw@10.0.0.1:8080"
    )


def test_migrate_legacy_profiles_on_unlock(manager_in_tmp, tmp_path):
    pm, _ = manager_in_tmp
    # Legacy profile written before any vault existed: credentials in
    # profiles.json, in the host:port:user:pass provider form.
    assert pm.add_profile("p3", "bob:hunter2@10.0.0.3:3128", "windows")
    assert "hunter2" in (tmp_path / "profiles.json").read_text(encoding="utf-8")

    vault = VaultService(store=VaultStore(tmp_path))
    vault.create(PW)
    pm.vault_service = vault
    result = vault.migrate_profiles(pm)
    assert result == {"migrated": ["p3"], "count": 1}
    raw = (tmp_path / "profiles.json").read_text(encoding="utf-8")
    assert "hunter2" not in raw
    assert pm.profiles["p3"].proxy == "http://10.0.0.3:3128"
    assert vault.resolve_proxy("p3", pm.profiles["p3"].proxy) == (
        "http://bob:hunter2@10.0.0.3:3128"
    )
    # Second migration is a no-op (idempotent).
    assert vault.migrate_profiles(pm) == {"migrated": [], "count": 0}


def test_no_vault_means_credentials_stay_put(manager_in_tmp, tmp_path):
    pm, _ = manager_in_tmp
    assert pm.add_profile("p1", "http://alice:s3cret-pw@10.0.0.1:8080", "windows")
    assert pm.profiles["p1"].proxy == "http://alice:s3cret-pw@10.0.0.1:8080"


def test_add_profile_refused_when_vault_locked(manager_in_tmp, tmp_path):
    pm, _ = manager_in_tmp
    vault = VaultService(store=VaultStore(tmp_path))
    vault.create(PW)
    vault.lock()
    pm.vault_service = vault
    assert pm.add_profile("p1", "http://alice:s3cret-pw@10.0.0.1:8080", "windows") is False
    assert "p1" not in pm.profiles


def test_rename_and_delete_move_vault_credentials(manager_in_tmp, tmp_path):
    pm, _ = manager_in_tmp
    vault = VaultService(store=VaultStore(tmp_path))
    vault.create(PW)
    pm.vault_service = vault
    assert pm.add_profile("p1", "http://alice:s3cret-pw@10.0.0.1:8080", "windows")
    assert pm.update_profile("p1", "p1b", "http://10.0.0.1:8080", "windows")
    assert vault.get_proxy_credentials("p1") is None
    assert vault.get_proxy_credentials("p1b") == {
        "username": "alice",
        "password": "s3cret-pw",
    }
    assert pm.delete_profile("p1b") is True
    assert vault.get_proxy_credentials("p1b") is None


def test_resolve_proxy_refuses_while_locked(manager_in_tmp, tmp_path):
    pm, _ = manager_in_tmp
    vault = VaultService(store=VaultStore(tmp_path))
    vault.create(PW)
    pm.vault_service = vault
    assert pm.add_profile("p1", "http://alice:s3cret-pw@10.0.0.1:8080", "windows")
    assert pm.add_profile("p2", "socks5://10.0.0.2:1080", "windows")
    vault.lock()
    with pytest.raises(VaultLockedError):
        vault.resolve_proxy("p1", pm.profiles["p1"].proxy)
    # A credential-less profile still resolves while locked.
    assert vault.resolve_proxy("p2", pm.profiles["p2"].proxy) == "socks5://10.0.0.2:1080"
    # No vault at all: resolve is the identity function.
    assert (
        VaultService(store=VaultStore(tmp_path / "other")).resolve_proxy(
            "p1", "http://alice:s3cret-pw@10.0.0.1:8080"
        )
        == "http://alice:s3cret-pw@10.0.0.1:8080"
    )


# ---------------------------------------------------------------------------
# Launcher: locked refusal + credential re-assembly
# ---------------------------------------------------------------------------


class _FakeProc:
    def poll(self):
        return None


@pytest.fixture()
def launcher(monkeypatch):
    spawned = []

    def spawn(profile):
        spawned.append(profile)
        return _FakeProc()

    monkeypatch.setattr(launcher_mod, "spawn_browser", spawn)
    monkeypatch.setattr(launcher_mod, "wait_for_exit", lambda *a: None)
    # No network: the proxy fail-safe must not run in these tests.
    monkeypatch.setattr(launcher_mod, "verify_proxy_before_launch", lambda *a: None)
    bl = BrowserLauncher()
    monkeypatch.setattr(bl, "_monitor_process", lambda *a: None)
    bl.spawned = spawned
    yield bl
    bl._active_sessions.clear()


def test_launcher_gets_full_proxy_after_unlock(launcher, manager_in_tmp, tmp_path):
    pm, _ = manager_in_tmp
    vault = VaultService(store=VaultStore(tmp_path))
    vault.create(PW)
    pm.vault_service = vault
    launcher.vault_service = vault
    assert pm.add_profile("p1", "http://alice:s3cret-pw@10.0.0.1:8080", "windows")
    profile = pm.profiles["p1"]
    assert profile.proxy == "http://10.0.0.1:8080"  # stored stripped

    assert launcher.start_thread(profile, lambda m: None) is True
    assert launcher.spawned[0].proxy == "http://alice:s3cret-pw@10.0.0.1:8080"
    assert launcher.spawned[0].name == "p1"


def test_launcher_refuses_while_locked(launcher, manager_in_tmp, tmp_path):
    pm, _ = manager_in_tmp
    vault = VaultService(store=VaultStore(tmp_path))
    vault.create(PW)
    pm.vault_service = vault
    launcher.vault_service = vault
    assert pm.add_profile("p1", "http://alice:s3cret-pw@10.0.0.1:8080", "windows")
    assert pm.add_profile("p2", "socks5://10.0.0.2:1080", "windows")
    vault.lock()

    logs = []
    assert launcher.start_thread(pm.profiles["p1"], logs.append) is True
    ok, error = launcher.wait_for_launch("p1", timeout=5)
    assert ok is False
    assert "locked" in (error or "").lower()
    assert launcher.spawned == []  # no browser was spawned

    # A credential-less profile still launches while locked.
    assert launcher.start_thread(pm.profiles["p2"], logs.append) is True
    assert launcher.spawned[0].proxy == "socks5://10.0.0.2:1080"


def test_launcher_without_vault_is_unchanged(launcher):
    assert launcher.start_thread(
        Profile(name="p", proxy="http://u:pw@10.0.0.1:8080"), lambda m: None
    )
    assert launcher.spawned[0].proxy == "http://u:pw@10.0.0.1:8080"


# ---------------------------------------------------------------------------
# API routes (bare router, like the licence API tests)
# ---------------------------------------------------------------------------


@pytest.fixture()
def api_client(tmp_path):
    service = VaultService(store=VaultStore(tmp_path))
    import src.api.routes.vault as vault_route

    vault_route._service = service
    app = FastAPI()
    app.include_router(vault_route.router, prefix="/api/v1")
    with TestClient(app) as client:
        yield client, service
    vault_route._service = None


def test_api_status_create_unlock_lock(api_client):
    client, _ = api_client
    assert client.get("/api/v1/vault/status").json() == {
        "exists": False,
        "locked": False,
        "unlocked": False,
        "secrets_count": None,
        "proxy_profiles": [],
        "migrated": [],
    }
    # Unlock with no vault -> 400; secrets with no vault -> 400.
    assert client.post("/api/v1/vault/unlock", json={"password": PW}).status_code == 400
    assert client.get("/api/v1/vault/secrets").status_code == 400
    # Too-short password -> 422 from the schema.
    assert client.post("/api/v1/vault/create", json={"password": "short"}).status_code == 422
    r = client.post("/api/v1/vault/create", json={"password": PW})
    assert r.status_code == 201
    assert r.json()["unlocked"] is True
    # Second create -> 409.
    assert client.post("/api/v1/vault/create", json={"password": NEW_PW}).status_code == 409
    assert client.post("/api/v1/vault/lock").json()["locked"] is True
    assert client.post("/api/v1/vault/unlock", json={"password": "wrong"}).status_code == 401
    r = client.post("/api/v1/vault/unlock", json={"password": PW})
    assert r.status_code == 200
    assert r.json()["unlocked"] is True


def test_api_secrets_while_locked_are_423(api_client):
    client, service = api_client
    client.post("/api/v1/vault/create", json={"password": PW})
    r = client.put("/api/v1/vault/secrets/k", json={"value": "v"})
    assert r.status_code == 200
    assert r.json() == {"key": "k", "value": "v"}
    assert client.get("/api/v1/vault/secrets").json() == {"keys": ["k"]}
    assert client.get("/api/v1/vault/secrets/k").json() == {"key": "k", "value": "v"}
    assert client.get("/api/v1/vault/secrets/nope").status_code == 404
    client.post("/api/v1/vault/lock")
    assert client.get("/api/v1/vault/secrets").status_code == 423
    assert client.put("/api/v1/vault/secrets/k", json={"value": "v"}).status_code == 423
    assert client.get("/api/v1/vault/secrets/k").status_code == 423
    assert client.delete("/api/v1/vault/secrets/k").status_code == 423
    # Status stays readable while locked.
    assert client.get("/api/v1/vault/status").json()["locked"] is True
    client.post("/api/v1/vault/unlock", json={"password": PW})
    r = client.delete("/api/v1/vault/secrets/k")
    assert r.status_code == 200
    assert r.json() == {"keys": []}


def test_api_change_password_and_reset(api_client):
    client, service = api_client
    assert (
        client.post(
            "/api/v1/vault/change-password",
            json={"old_password": PW, "new_password": NEW_PW},
        ).status_code
        == 400
    )  # no vault yet
    client.post("/api/v1/vault/create", json={"password": PW})
    client.put("/api/v1/vault/secrets/k", json={"value": "v"})
    client.post("/api/v1/vault/lock")
    # Reset while locked -> 423.
    assert client.post("/api/v1/vault/reset").status_code == 423
    # Wrong old password -> 401.
    assert (
        client.post(
            "/api/v1/vault/change-password",
            json={"old_password": "wrong", "new_password": NEW_PW},
        ).status_code
        == 401
    )
    r = client.post(
        "/api/v1/vault/change-password",
        json={"old_password": PW, "new_password": NEW_PW},
    )
    assert r.status_code == 200
    assert r.json()["unlocked"] is True
    assert client.get("/api/v1/vault/secrets/k").json()["value"] == "v"
    r = client.post("/api/v1/vault/reset")
    assert r.status_code == 200
    assert r.json()["exists"] is False
    assert client.get("/api/v1/vault/status").json()["exists"] is False


# ---------------------------------------------------------------------------
# Full app: 423 while locked, works after unlock
# ---------------------------------------------------------------------------


def test_full_app_returns_423_while_locked(tmp_path, monkeypatch):
    import src.api.routes.vault as vault_route
    import src.services.vault.service as vault_svc_mod
    import src.services.vault.store as vault_store_mod

    monkeypatch.chdir(tmp_path)
    data_dir = str(tmp_path / "data")
    monkeypatch.setattr(vault_svc_mod, "DATA_DIR", data_dir)
    monkeypatch.setattr(vault_store_mod, "DATA_DIR", data_dir)
    # Keep profiles/logs in tmp_path too, not the per-user data dir
    # (config defaults are absolute since the data-loss fix).
    import src.services.profile.manager as mgr_mod

    monkeypatch.setattr(mgr_mod, "DATA_DIR", str(tmp_path / "camoufox_data"))
    monkeypatch.setattr(mgr_mod, "PROFILES_FILE", str(tmp_path / "profiles.json"))
    import src.core.container as container_mod

    monkeypatch.setattr(container_mod, "LOG_DIR", str(tmp_path / "logs"))
    svc = VaultService.shared()
    svc.create(PW)
    svc.lock()
    vault_route._service = svc
    try:
        from src.api.app import create_app
        from src.core.container import Container

        container = Container()
        client = TestClient(create_app(container), base_url="http://127.0.0.1")
        # Profile/secret operations are refused while locked...
        assert client.get("/api/v1/profiles").status_code == 423
        assert client.get("/api/v1/browser").status_code == 423
        assert client.post("/api/v1/profiles", json={"name": "p"}).status_code == 423
        # ...but vault status/unlock and health stay reachable.
        assert client.get("/api/v1/vault/status").status_code == 200
        assert client.get("/api/v1/health").status_code == 200
        assert client.get("/").status_code == 200
        # Wrong password keeps the lock; the right one lifts it.
        assert client.post("/api/v1/vault/unlock", json={"password": "wrong"}).status_code == 401
        assert client.get("/api/v1/profiles").status_code == 423
        r = client.post("/api/v1/vault/unlock", json={"password": PW})
        assert r.status_code == 200
        assert client.get("/api/v1/profiles").status_code == 200
        # Locking again re-applies the 423.
        assert client.post("/api/v1/vault/lock").status_code == 200
        assert client.get("/api/v1/profiles").status_code == 423
    finally:
        vault_route._service = None
        VaultService._SHARED.clear()


def test_full_app_without_vault_is_unlocked(tmp_path, monkeypatch):
    """No vault.json anywhere -> the API behaves exactly as before."""
    import src.services.vault.service as vault_svc_mod
    import src.services.vault.store as vault_store_mod

    monkeypatch.chdir(tmp_path)
    data_dir = str(tmp_path / "data")
    monkeypatch.setattr(vault_svc_mod, "DATA_DIR", data_dir)
    monkeypatch.setattr(vault_store_mod, "DATA_DIR", data_dir)
    # Keep profiles/logs in tmp_path too, not the per-user data dir
    # (config defaults are absolute since the data-loss fix).
    import src.services.profile.manager as mgr_mod

    monkeypatch.setattr(mgr_mod, "DATA_DIR", str(tmp_path / "camoufox_data"))
    monkeypatch.setattr(mgr_mod, "PROFILES_FILE", str(tmp_path / "profiles.json"))
    import src.core.container as container_mod

    monkeypatch.setattr(container_mod, "LOG_DIR", str(tmp_path / "logs"))
    try:
        from src.api.app import create_app
        from src.core.container import Container

        client = TestClient(create_app(Container()), base_url="http://127.0.0.1")
        assert client.get("/api/v1/profiles").status_code == 200
        assert client.get("/api/v1/vault/status").json()["exists"] is False
    finally:
        VaultService._SHARED.clear()
