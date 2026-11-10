"""Per-profile browser extensions: validation, store, launch wiring, API.

No real browser and no network: .crx/.xpi files are built in-test.
"""

from __future__ import annotations

import io
import json
import struct
import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.routes.extensions import router as extensions_router
from src.core.container import Container
from src.services.browser import extensions as ext


def make_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def manifest(name="Test Ext", version="1.2.3", **extra) -> dict:
    m = {"manifest_version": 3, "name": name, "version": version}
    m.update(extra)
    return m


def make_xpi(name="Test Ext", version="1.2.3", signed=False, **extra) -> bytes:
    files = {"manifest.json": json.dumps(manifest(name, version, **extra)).encode()}
    if signed:
        files["META-INF/mozilla.rsa"] = b"fake-signature"
        files["META-INF/mozilla.sf"] = b"fake-signature-file"
    return make_zip(files)


def make_crx(name="Test Ext", version="1.2.3", **extra) -> bytes:
    payload = make_zip({"manifest.json": json.dumps(manifest(name, version, **extra)).encode()})
    # CRX v3: magic + version + header_size(0) + zip payload.
    return b"Cr24" + struct.pack("<II", 3, 0) + payload


def make_crx_v2(name="Test Ext", version="1.2.3") -> bytes:
    payload = make_zip({"manifest.json": json.dumps(manifest(name, version)).encode()})
    key, sig = b"K" * 32, b"S" * 16
    # CRX v2: magic + version + public-key length + signature length, then key, signature, zip.
    return b"Cr24" + struct.pack("<III", 2, len(key), len(sig)) + key + sig + payload


# --- validation ------------------------------------------------------------


def test_crx_validates_and_reports_chrome_signed():
    v = ext.validate_upload("ublock.crx", make_crx())
    assert v.engine == "chrome"
    assert v.signed is True
    assert v.manifest["name"] == "Test Ext"
    assert v.manifest["version"] == "1.2.3"


def test_crx_v2_validates():
    assert ext.validate_upload("old.crx", make_crx_v2()).engine == "chrome"


def test_xpi_validates_and_reports_signed_flag():
    signed = ext.validate_upload("addon.xpi", make_xpi(signed=True))
    assert signed.engine == "firefox" and signed.signed is True
    unsigned = ext.validate_upload("addon.xpi", make_xpi())
    assert unsigned.engine == "firefox" and unsigned.signed is False


def test_xpi_gecko_id_is_recorded():
    v = ext.validate_upload(
        "addon.xpi",
        make_xpi(browser_specific_settings={"gecko": {"id": "addon@example.com"}}),
    )
    assert v.manifest_id == "addon@example.com"


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("bad.crx", b"not a crx at all"),
        ("bad.crx", b"Cr24" + struct.pack("<I", 99) + b"PK\x03\x04"),
        ("bad.crx", make_xpi()),  # zip bytes, no Cr24 header
        ("bad.crx", b"Cr24" + struct.pack("<II", 3, 0) + b"no zip here"),
        ("bad.xpi", b"not a zip"),
        ("bad.xpi", make_zip({"readme.txt": b"no manifest"})),
        ("bad.xpi", make_zip({"manifest.json": b"{not json"})),
        ("bad.xpi", make_zip({"manifest.json": b"[1, 2]"})),
        ("bad.xpi", make_zip({"manifest.json": json.dumps({"version": "1"}).encode()})),
        ("bad.xpi", make_zip({"manifest.json": json.dumps({"name": "x"}).encode()})),
        (
            "bad.xpi",
            make_zip(
                {
                    "manifest.json": json.dumps(
                        {"name": "x", "version": "1", "manifest_version": 9}
                    ).encode()
                }
            ),
        ),
        ("bad.zip", make_zip({"manifest.json": b"{}"})),
        ("bad.txt", b"hello"),
        ("empty.crx", b""),
    ],
)
def test_invalid_uploads_rejected(filename, data):
    with pytest.raises(ext.ExtensionError):
        ext.validate_upload(filename, data)


def test_zip_slip_rejected():
    with pytest.raises(ext.ExtensionError):
        ext.validate_upload(
            "evil.xpi",
            make_zip({"../escape.txt": b"x", "manifest.json": b'{"name":"x","version":"1"}'}),
        )


def test_oversized_archive_rejected(monkeypatch):
    monkeypatch.setattr(ext, "MAX_EXTENSION_BYTES", 10)
    with pytest.raises(ext.ExtensionError):
        ext.validate_upload("big.xpi", make_xpi())


def test_wrong_suffix_rejected():
    with pytest.raises(ext.ExtensionError):
        ext.validate_upload("addon.crx", make_xpi())
    with pytest.raises(ext.ExtensionError):
        ext.validate_upload("addon.xpi", make_crx())


# --- store round-trip / manage ----------------------------------------------


def test_install_list_roundtrip(tmp_path):
    profile = tmp_path / "alice"
    rec = ext.install_extension(profile, "ublock.crx", make_crx("uBlock", "1.0"))
    assert rec.engine == "chrome" and rec.enabled is True
    assert (ext.extensions_root(profile) / rec.dir_name / "manifest.json").is_file()
    assert (ext.metadata_path(profile)).is_file()
    stored = json.loads(ext.metadata_path(profile).read_text())
    assert stored[0]["name"] == "uBlock"
    listed = ext.list_extensions(profile)
    assert [r.id for r in listed] == [rec.id]
    # A fresh load reads the same record back.
    assert ext.get_extension(profile, rec.id).name == "uBlock"


def test_install_xpi_and_crx_side_by_side(tmp_path):
    profile = tmp_path / "alice"
    crx = ext.install_extension(profile, "a.crx", make_crx("Chrome One", "1"))
    xpi = ext.install_extension(profile, "b.xpi", make_xpi("Firefox One", "2"))
    assert len(ext.list_extensions(profile)) == 2
    assert {r.engine for r in ext.list_extensions(profile)} == {"chrome", "firefox"}
    assert crx.id != xpi.id


def test_install_wrong_engine_for_profile(tmp_path):
    profile = tmp_path / "alice"
    with pytest.raises(ext.ExtensionError, match="needs an .xpi file"):
        ext.install_extension(profile, "a.crx", make_crx(), engine="camoufox")
    with pytest.raises(ext.ExtensionError, match="needs a .crx file"):
        ext.install_extension(profile, "b.xpi", make_xpi(), engine="chrome")
    with pytest.raises(ext.ExtensionError, match="Unknown profile engine"):
        ext.install_extension(profile, "b.xpi", make_xpi(), engine="firefox")


def test_reinstall_keeps_enabled_state_and_id(tmp_path):
    profile = tmp_path / "alice"
    first = ext.install_extension(profile, "a.crx", make_crx("Same", "1"))
    ext.set_enabled(profile, first.id, False)
    second = ext.install_extension(profile, "a.crx", make_crx("Same", "1"))
    assert second.id == first.id
    assert second.enabled is False
    assert len(ext.list_extensions(profile)) == 1


def test_enable_disable_remove(tmp_path):
    profile = tmp_path / "alice"
    rec = ext.install_extension(profile, "a.xpi", make_xpi())
    assert ext.set_enabled(profile, rec.id, False).enabled is False
    assert ext.get_extension(profile, rec.id).enabled is False
    assert ext.set_enabled(profile, rec.id, True).enabled is True
    ext.remove_extension(profile, rec.id)
    assert ext.list_extensions(profile) == []
    assert not (ext.extensions_root(profile) / rec.dir_name).exists()
    with pytest.raises(ext.ExtensionNotFoundError):
        ext.remove_extension(profile, rec.id)
    with pytest.raises(ext.ExtensionNotFoundError):
        ext.set_enabled(profile, rec.id, True)
    with pytest.raises(ext.ExtensionNotFoundError):
        ext.get_extension(profile, rec.id)


def test_corrupt_store_raises(tmp_path):
    profile = tmp_path / "alice"
    ext.extensions_root(profile).mkdir(parents=True)
    ext.metadata_path(profile).write_text("{not json", encoding="utf-8")
    with pytest.raises(ext.ExtensionError):
        ext.list_extensions(profile)


# --- launch wiring -----------------------------------------------------------


def test_chrome_load_extension_arg(tmp_path):
    profile = tmp_path / "alice"
    assert ext.chrome_load_extension_arg(profile) is None
    crx = ext.install_extension(profile, "a.crx", make_crx("Chrome One", "1"))
    ext.install_extension(profile, "b.xpi", make_xpi("Firefox One", "2"))
    arg = ext.chrome_load_extension_arg(profile)
    assert arg is not None
    assert arg.startswith("--load-extension=")
    assert str(ext.extensions_root(profile) / crx.dir_name) in arg
    assert "Firefox One" not in arg
    ext.set_enabled(profile, crx.id, False)
    assert ext.chrome_load_extension_arg(profile) is None


def test_camoufox_addon_dirs(tmp_path):
    profile = tmp_path / "alice"
    assert ext.camoufox_addon_dirs(profile) == []
    xpi = ext.install_extension(profile, "b.xpi", make_xpi("Firefox One", "2"))
    ext.install_extension(profile, "a.crx", make_crx("Chrome One", "1"))
    dirs = ext.camoufox_addon_dirs(profile)
    assert dirs == [str((ext.extensions_root(profile) / xpi.dir_name).resolve())]
    ext.set_enabled(profile, xpi.id, False)
    assert ext.camoufox_addon_dirs(profile) == []


def test_chrome_arg_with_two_extensions_is_one_comma_flag(tmp_path):
    profile = tmp_path / "alice"
    ext.install_extension(profile, "a.crx", make_crx("One", "1"))
    ext.install_extension(profile, "b.crx", make_crx("Two", "2"))
    arg = ext.chrome_load_extension_arg(profile)
    assert arg is not None and arg.count("--load-extension=") == 1
    assert arg.count(",") == 1


# --- API routes --------------------------------------------------------------


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    # The app reads profiles.json through the manager module's own
    # PROFILES_FILE/DATA_DIR bindings (config defaults are absolute
    # since the data-loss fix) — point them at tmp_path.
    import src.services.profile.manager as mgr_mod

    monkeypatch.setattr(mgr_mod, "DATA_DIR", str(tmp_path / "camoufox_data"))
    monkeypatch.setattr(mgr_mod, "PROFILES_FILE", str(tmp_path / "profiles.json"))
    import src.core.container as container_mod

    monkeypatch.setattr(container_mod, "LOG_DIR", str(tmp_path / "logs"))
    (tmp_path / "profiles.json").write_text(
        json.dumps(
            {
                "c1": {"name": "c1", "proxy": None, "os_type": "windows", "engine": "chrome"},
                "f1": {"name": "f1", "proxy": None, "os_type": "windows", "engine": "camoufox"},
            }
        ),
        encoding="utf-8",
    )
    app = FastAPI()
    app.state.container = Container()
    app.include_router(extensions_router, prefix="/api/v1")
    return TestClient(app, base_url="http://127.0.0.1")


def test_api_list_empty_and_unknown_profile(api):
    assert api.get("/api/v1/profiles/c1/extensions").json() == {
        "profile": "c1",
        "engine": "chrome",
        "extensions": [],
        "browser_running": False,
    }
    assert api.get("/api/v1/profiles/nope/extensions").status_code == 404


def test_api_install_list_toggle_delete(api):
    up = api.post(
        "/api/v1/profiles/c1/extensions",
        files={"file": ("ublock.crx", make_crx("uBlock", "1.0"), "application/octet-stream")},
    )
    assert up.status_code == 201, up.text
    body = up.json()
    assert body["name"] == "uBlock" and body["enabled"] is True
    assert body["applies_on_next_launch"] is False
    ext_id = body["id"]

    listed = api.get("/api/v1/profiles/c1/extensions").json()
    assert [e["id"] for e in listed["extensions"]] == [ext_id]

    off = api.patch(f"/api/v1/profiles/c1/extensions/{ext_id}", json={"enabled": False})
    assert off.status_code == 200 and off.json()["enabled"] is False

    gone = api.delete(f"/api/v1/profiles/c1/extensions/{ext_id}")
    assert gone.status_code == 200
    assert api.get("/api/v1/profiles/c1/extensions").json()["extensions"] == []
    assert api.delete(f"/api/v1/profiles/c1/extensions/{ext_id}").status_code == 404
    assert (
        api.patch(f"/api/v1/profiles/c1/extensions/{ext_id}", json={"enabled": True}).status_code
        == 404
    )


def test_api_install_wrong_engine_and_corrupt(api):
    bad = api.post(
        "/api/v1/profiles/f1/extensions",
        files={"file": ("a.crx", make_crx(), "application/octet-stream")},
    )
    assert bad.status_code == 400
    bad2 = api.post(
        "/api/v1/profiles/f1/extensions",
        files={"file": ("b.xpi", b"not a zip", "application/octet-stream")},
    )
    assert bad2.status_code == 400
    assert (
        api.post(
            "/api/v1/profiles/nope/extensions",
            files={"file": ("b.xpi", make_xpi(), "application/octet-stream")},
        ).status_code
        == 404
    )


def test_api_install_xpi_on_camoufox_profile(api):
    up = api.post(
        "/api/v1/profiles/f1/extensions",
        files={
            "file": (
                "addon.xpi",
                make_xpi("Fox Addon", "2", signed=True),
                "application/octet-stream",
            )
        },
    )
    assert up.status_code == 201, up.text
    assert up.json()["engine"] == "firefox"
    assert up.json()["signed"] is True


def test_api_running_browser_blocks_toggle_and_delete_but_not_install(api, monkeypatch):
    # The test app's container holds the launcher; fake a running browser.
    launcher = api.app.state.container.browser_launcher
    monkeypatch.setattr(launcher, "is_running", lambda name: True)
    up = api.post(
        "/api/v1/profiles/c1/extensions",
        files={"file": ("a.crx", make_crx(), "application/octet-stream")},
    )
    assert up.status_code == 201
    assert up.json()["applies_on_next_launch"] is True
    ext_id = up.json()["id"]
    assert (
        api.patch(f"/api/v1/profiles/c1/extensions/{ext_id}", json={"enabled": False}).status_code
        == 409
    )
    assert api.delete(f"/api/v1/profiles/c1/extensions/{ext_id}").status_code == 409
    assert api.get("/api/v1/profiles/c1/extensions").json()["browser_running"] is True
