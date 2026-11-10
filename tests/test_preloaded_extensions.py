"""Preloaded extensions: manifest, bundle integrity, install, API.

No real browser and no network: bundled files are the ones shipped in the
repo, and the download-on-demand path is exercised with a fake opener.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.routes.extensions import router as extensions_router
from src.core.container import Container
from src.services.browser import extensions as ext
from src.services.browser import preloaded as pre


def make_xpi_bytes(name="Fake Fetch", version="9.9") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "manifest.json",
            json.dumps({"manifest_version": 2, "name": name, "version": version}).encode(),
        )
    return buf.getvalue()


class FakeResponse:
    """Minimal urlopen stand-in: read() in chunks, usable as a context manager."""

    def __init__(self, data: bytes):
        self._data = data

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            chunk, self._data = self._data, b""
            return chunk
        chunk, self._data = self._data[:n], self._data[n:]
        return chunk

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc) -> bool:
        return False


# --- manifest --------------------------------------------------------------


def test_manifest_loads_and_is_well_formed():
    entries = pre.load_preloaded()
    assert len(entries) >= 20, "expected at least 20 preloaded entries"
    bundled = [e for e in entries if e.bundled]
    assert len(bundled) >= 13, "expected at least 13 bundled extensions"
    assert len({e.id for e in entries}) == len(entries), "duplicate preloaded ids"
    assert len({e.name for e in bundled}) >= 13, "expected 13+ distinct bundled tools"
    for e in entries:
        assert e.id and e.name and e.version and e.licence and e.source_url
        assert e.engine in ("chrome", "firefox")
        assert isinstance(e.permissions, list) and e.permissions
        assert e.default_enabled is False, f"{e.id} must not default to enabled"
        assert e.source_url.startswith(
            ("https://addons.mozilla.org/", "https://chromewebstore.google.com/")
        )
        if e.bundled:
            assert e.file, f"{e.id} is bundled but names no file"
            assert e.sha256 and e.size_bytes and e.size_bytes > 0
        if e.fetchable:
            assert e.download_url and e.sha256


def test_licences_recorded_for_all():
    for e in pre.load_preloaded():
        assert isinstance(e.licence, str) and e.licence.strip(), f"{e.id} has no licence"


def test_manifest_rejects_policy_violations(tmp_path):
    base = pre.load_preloaded()
    raw = {"extensions": [e.to_dict() for e in base]}

    enabled = json.loads(json.dumps(raw))
    enabled["extensions"][0]["default_enabled"] = True
    p = tmp_path / "bad1.json"
    p.write_text(json.dumps(enabled), encoding="utf-8")
    with pytest.raises(pre.PreloadedError, match="must not default to enabled"):
        pre.load_preloaded(p)

    dup = json.loads(json.dumps(raw))
    dup["extensions"].append(dup["extensions"][0])
    p = tmp_path / "bad2.json"
    p.write_text(json.dumps(dup), encoding="utf-8")
    with pytest.raises(pre.PreloadedError, match="Duplicate"):
        pre.load_preloaded(p)

    bad_engine = json.loads(json.dumps(raw))
    bad_engine["extensions"][0]["engine"] = "safari"
    p = tmp_path / "bad3.json"
    p.write_text(json.dumps(bad_engine), encoding="utf-8")
    with pytest.raises(pre.PreloadedError, match="unknown engine"):
        pre.load_preloaded(p)

    p = tmp_path / "bad4.json"
    p.write_text("{not json", encoding="utf-8")
    with pytest.raises(pre.PreloadedError):
        pre.load_preloaded(p)


def test_unknown_preloaded_id():
    with pytest.raises(pre.PreloadedNotFoundError):
        pre.get_preloaded("no-such-extension")


# --- bundle integrity --------------------------------------------------------


def test_every_bundled_file_exists_and_validates():
    total = 0
    for e in pre.load_preloaded():
        if not e.bundled:
            continue
        path = pre.PRELOADED_DIR / e.file
        assert path.is_file(), f"bundled file missing: {e.file}"
        data = path.read_bytes()
        assert len(data) == e.size_bytes, f"{e.id} size mismatch"
        assert hashlib.sha256(data).hexdigest() == e.sha256, f"{e.id} SHA-256 mismatch"
        validated = ext.validate_upload(e.file, data)
        assert validated.engine == e.engine, f"{e.id} engine mismatch"
        assert validated.manifest["version"] == e.version, f"{e.id} version mismatch"
        total += len(data)
    assert total <= 100 * 1024 * 1024, f"bundle exceeds 100 MB: {total}"
    assert total > 0


# --- install from bundle -----------------------------------------------------


def test_install_bundled_firefox_on_camoufox_profile(tmp_path):
    profile = tmp_path / "f1"
    rec = pre.install_preloaded(profile, "ublock-origin-firefox", profile_engine="camoufox")
    assert rec.engine == "firefox" and rec.name == "uBlock Origin"
    assert rec.version == "1.76.0" and rec.enabled is True
    assert (ext.extensions_root(profile) / rec.dir_name / "manifest.json").is_file()
    assert pre.get_preloaded("ublock-origin-firefox").engine == "firefox"


def test_install_bundled_chrome_on_chrome_profile(tmp_path):
    profile = tmp_path / "c1"
    rec = pre.install_preloaded(profile, "dark-reader-chrome", profile_engine="chrome")
    assert rec.engine == "chrome" and rec.name == "Dark Reader"
    assert (ext.extensions_root(profile) / rec.dir_name / "manifest.json").is_file()


def test_install_bundled_without_engine_check(tmp_path):
    profile = tmp_path / "any"
    rec = pre.install_preloaded(profile, "singlefile-firefox")
    assert rec.engine == "firefox"


def test_install_wrong_engine_rejected(tmp_path):
    profile = tmp_path / "c1"
    with pytest.raises(pre.PreloadedError, match="camoufox"):
        pre.install_preloaded(profile, "dark-reader-chrome", profile_engine="camoufox")
    with pytest.raises(pre.PreloadedError, match="chrome"):
        pre.install_preloaded(profile, "ublock-origin-firefox", profile_engine="chrome")
    with pytest.raises(pre.PreloadedError, match="Unknown profile engine"):
        pre.install_preloaded(profile, "dark-reader-chrome", profile_engine="firefox")


def test_install_unknown_and_store_only_rejected(tmp_path):
    profile = tmp_path / "c1"
    with pytest.raises(pre.PreloadedNotFoundError):
        pre.install_preloaded(profile, "nope")
    with pytest.raises(pre.PreloadedError, match="official store"):
        pre.install_preloaded(profile, "bitwarden-chrome", profile_engine="chrome")
    with pytest.raises(pre.PreloadedError, match="official store"):
        pre.install_preloaded(profile, "adguard-adblocker-firefox", profile_engine="camoufox")


# --- download-on-demand ------------------------------------------------------


def test_download_on_demand_entries_have_valid_source_and_no_file():
    entries = [e for e in pre.load_preloaded() if e.fetchable]
    assert entries, "expected at least one download-on-demand entry"
    for e in entries:
        assert e.bundled is False and e.file is None
        assert e.download_url and e.download_url.startswith("https://")
        assert url_host(e.download_url) in pre.ALLOWED_DOWNLOAD_HOSTS
        assert e.sha256 and e.size_bytes and e.size_bytes > 0


def url_host(url: str) -> str:
    from urllib.parse import urlparse

    return urlparse(url).hostname or ""


def test_fetch_path_with_fake_opener(tmp_path):
    data = make_xpi_bytes()
    entry = pre.PreloadedEntry(
        id="fake-fetch",
        name="Fake Fetch",
        version="9.9",
        engine="firefox",
        licence="MIT",
        source_url="https://addons.mozilla.org/firefox/addon/fake/",
        download_url="https://addons.mozilla.org/firefox/downloads/file/1/fake-9.9.xpi",
        fetchable=True,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
    )
    fetched = pre.fetch_preloaded_bytes(entry, opener=lambda url, timeout: FakeResponse(data))
    assert fetched == data
    # The fetched bytes then install through the same path
    # install_preloaded uses for bundled entries:
    profile = tmp_path / "f1"
    rec = ext.install_extension(profile, "fake-fetch-9.9.xpi", fetched, engine="camoufox")
    assert rec.name == "Fake Fetch"


def test_fetch_rejects_hash_mismatch_and_untrusted_host():
    data = make_xpi_bytes()
    entry = pre.PreloadedEntry(
        id="fake-fetch",
        name="Fake Fetch",
        version="9.9",
        engine="firefox",
        licence="MIT",
        source_url="https://addons.mozilla.org/firefox/addon/fake/",
        download_url="https://addons.mozilla.org/firefox/downloads/file/1/fake-9.9.xpi",
        fetchable=True,
        sha256="0" * 64,
        size_bytes=len(data),
    )
    with pytest.raises(pre.PreloadedFetchError, match="SHA-256"):
        pre.fetch_preloaded_bytes(entry, opener=lambda url, timeout: FakeResponse(data))

    evil = pre.PreloadedEntry(
        id="evil",
        name="Evil",
        version="1",
        engine="firefox",
        licence="MIT",
        source_url="https://example.com/",
        download_url="https://example.com/evil.xpi",
        fetchable=True,
        sha256=hashlib.sha256(data).hexdigest(),
    )
    with pytest.raises(pre.PreloadedFetchError, match="untrusted host"):
        pre.fetch_preloaded_bytes(evil, opener=lambda url, timeout: FakeResponse(data))


def test_fetch_install_uses_manifest_entry_with_fake_opener(tmp_path, monkeypatch):
    # Point install_preloaded at a synthetic manifest so the whole path
    # (manifest -> fetch -> validate -> install) runs without network.
    data = make_xpi_bytes()
    entry = pre.PreloadedEntry(
        id="fake-fetch",
        name="Fake Fetch",
        version="9.9",
        engine="firefox",
        licence="MIT",
        source_url="https://addons.mozilla.org/firefox/addon/fake/",
        download_url="https://addons.mozilla.org/firefox/downloads/file/1/fake-9.9.xpi",
        fetchable=True,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
    )
    manifest = tmp_path / "preloaded.json"
    manifest.write_text(json.dumps({"extensions": [entry.to_dict()]}), encoding="utf-8")
    profile = tmp_path / "f1"
    rec = pre.install_preloaded(
        profile,
        "fake-fetch",
        profile_engine="camoufox",
        manifest=manifest,
        opener=lambda url, timeout: FakeResponse(data),
    )
    assert rec.name == "Fake Fetch" and rec.engine == "firefox"
    assert (ext.extensions_root(profile) / rec.dir_name / "manifest.json").is_file()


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


def test_api_list_preloaded(api):
    resp = api.get("/api/v1/profiles/preloaded")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total_bundled_bytes"] > 0
    assert body["total_bundled_bytes"] <= 100 * 1024 * 1024
    ids = {e["id"] for e in body["extensions"]}
    assert "ublock-origin-firefox" in ids and "dark-reader-chrome" in ids
    assert "localcdn-firefox" in ids and "bitwarden-chrome" in ids
    for e in body["extensions"]:
        assert e["licence"] and e["default_enabled"] is False


def test_api_install_preloaded_bundled(api):
    up = api.post("/api/v1/profiles/f1/extensions/preloaded/ublock-origin-firefox")
    assert up.status_code == 201, up.text
    assert up.json()["name"] == "uBlock Origin"
    assert up.json()["applies_on_next_launch"] is False
    listed = api.get("/api/v1/profiles/f1/extensions").json()
    assert [e["name"] for e in listed["extensions"]] == ["uBlock Origin"]

    up2 = api.post("/api/v1/profiles/c1/extensions/preloaded/dark-reader-chrome")
    assert up2.status_code == 201, up2.text
    assert up2.json()["engine"] == "chrome"


def test_api_install_preloaded_errors(api):
    assert api.post("/api/v1/profiles/c1/extensions/preloaded/nope").status_code == 404
    wrong = api.post("/api/v1/profiles/c1/extensions/preloaded/ublock-origin-firefox")
    assert wrong.status_code == 400, wrong.text
    store_only = api.post("/api/v1/profiles/c1/extensions/preloaded/bitwarden-chrome")
    assert store_only.status_code == 400, store_only.text
    assert "chromewebstore.google.com" in store_only.json()["detail"]
    assert (
        api.post("/api/v1/profiles/nope/extensions/preloaded/dark-reader-chrome").status_code == 404
    )
