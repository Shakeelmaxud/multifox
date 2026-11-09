"""Wave-4 fix pass B regressions.

One test per fix; nothing here weakens an existing assertion.
"""

from __future__ import annotations

import io
import json
import re
import struct
import types
import zipfile
from pathlib import Path

import pytest

from src.services.browser import extensions as ext
from src.services.browser import preloaded as pre

REPO = Path(__file__).resolve().parents[1]
PANEL = REPO / "src" / "web" / "index.html"


# --- shared builders ---------------------------------------------------------


def make_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def make_crx_files(
    name: str = "__MSG_extName__",
    version: str = "1.0",
    description: str = "__MSG_extShortDesc__",
    default_locale: str = "en",
    locales: dict[str, dict] | None = None,
) -> bytes:
    manifest = {
        "manifest_version": 3,
        "name": name,
        "version": version,
        "description": description,
        "default_locale": default_locale,
    }
    files = {"manifest.json": json.dumps(manifest).encode()}
    for locale, messages in (locales or {}).items():
        files[f"_locales/{locale}/messages.json"] = json.dumps(messages).encode()
    payload = make_zip(files)
    # CRX v3: magic + version + header_size(0) + zip payload.
    return b"Cr24" + struct.pack("<II", 3, 0) + payload


def make_xpi_files(
    name: str = "__MSG_extName__",
    version: str = "1.0",
    default_locale: str = "en",
    locales: dict[str, dict] | None = None,
) -> bytes:
    manifest = {
        "manifest_version": 2,
        "name": name,
        "version": version,
        "default_locale": default_locale,
    }
    files = {"manifest.json": json.dumps(manifest).encode()}
    for locale, messages in (locales or {}).items():
        files[f"_locales/{locale}/messages.json"] = json.dumps(messages).encode()
    return make_zip(files)


def _messages(**pairs: str) -> dict:
    return {k: {"message": v} for k, v in pairs.items()}


# --- Fix 3: preloaded wrong-engine message names the ENTRY's engine ---------


def test_preloaded_wrong_engine_names_entry_engine(tmp_path):
    profile = tmp_path / "p"
    # Firefox uBlock Origin into a Chrome profile: the message must say
    # the extension is Firefox (.xpi) — not "a Chrome (.crx) extension".
    with pytest.raises(pre.PreloadedError) as exc:
        pre.install_preloaded(profile, "ublock-origin-firefox", profile_engine="chrome")
    assert "Firefox (.xpi)" in str(exc.value)
    assert "runs the chrome engine" in str(exc.value)
    assert "is a Chrome (.crx) extension" not in str(exc.value)


def test_preloaded_wrong_engine_names_chrome_entry(tmp_path):
    profile = tmp_path / "p"
    with pytest.raises(pre.PreloadedError) as exc:
        pre.install_preloaded(profile, "dark-reader-chrome", profile_engine="camoufox")
    assert "Chrome (.crx)" in str(exc.value)
    assert "runs the camoufox engine" in str(exc.value)
    assert "is a Firefox (.xpi) extension" not in str(exc.value)


# --- Fix 4: Chrome __MSG_ names resolve from _locales at install time -------


def test_install_localized_crx_resolves_name_and_description(tmp_path):
    data = make_crx_files(
        locales={
            "en": _messages(
                extName="uBlock Origin Lite", extShortDesc="An efficient content blocker."
            )
        }
    )
    rec = ext.install_extension(tmp_path / "p", "ublock-lite.crx", data, engine="chrome")
    assert rec.name == "uBlock Origin Lite"
    assert rec.description == "An efficient content blocker."
    # The stored record (what the API returns) shows the resolved name.
    stored = ext.load_store(tmp_path / "p")
    assert stored[0].name == "uBlock Origin Lite"
    assert "__MSG_" not in stored[0].name and "__MSG_" not in stored[0].description


def test_install_localized_crx_falls_back_to_en_locale(tmp_path):
    # default_locale "fr" has no messages; the English bundle is the fallback.
    data = make_crx_files(
        default_locale="fr",
        locales={"en": _messages(extName="Resolved Name", extShortDesc="Resolved desc.")},
    )
    rec = ext.install_extension(tmp_path / "p", "fake.crx", data, engine="chrome")
    assert rec.name == "Resolved Name"
    assert rec.description == "Resolved desc."


def test_install_localized_crx_falls_back_to_entry_name_then_placeholder(tmp_path):
    # No _locales at all: the preloaded entry name wins over the placeholder.
    data = make_crx_files(locales={})
    rec = ext.install_extension(
        tmp_path / "p", "fake.crx", data, engine="chrome", fallback_name="Entry Name"
    )
    assert rec.name == "Entry Name"
    # With no fallback either, the raw placeholder is the last resort.
    rec2 = ext.install_extension(tmp_path / "p2", "fake.crx", data, engine="chrome")
    assert rec2.name == "__MSG_extName__"


def test_install_localized_xpi_resolves_name(tmp_path):
    data = make_xpi_files(locales={"en": _messages(extName="Fake Firefox Ext")})
    rec = ext.install_extension(tmp_path / "p", "fake.xpi", data, engine="camoufox")
    assert rec.name == "Fake Firefox Ext"


def test_install_plain_name_is_untouched(tmp_path):
    data = make_crx_files(name="Plain Name", description="Plain desc.")
    rec = ext.install_extension(tmp_path / "p", "plain.crx", data, engine="chrome")
    assert rec.name == "Plain Name"
    assert rec.description == "Plain desc."


def test_bundled_chrome_extensions_no_longer_show_placeholders(tmp_path):
    # Every bundled .crx installs with a resolved (non-placeholder) name.
    for entry in pre.load_preloaded():
        if entry.engine != "chrome" or not entry.bundled:
            continue
        rec = pre.install_preloaded(tmp_path / entry.id, entry.id, profile_engine="chrome")
        assert "__MSG_" not in rec.name, entry.id
        assert "__MSG_" not in rec.description, entry.id


# --- Fix 5 (desktop): tag-chip click is an exact tag filter -----------------


@pytest.fixture()
def manager_in_tmp(tmp_path, monkeypatch):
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
    from src.services.profile.manager import ProfileManager

    return ProfileManager()


def test_find_by_tag_is_exact_not_substring(manager_in_tmp):
    pm = manager_in_tmp
    assert pm.add_profile("worker", "", "windows", tags=["work"]) is True
    assert pm.add_profile("net", "", "windows", tags=["network"]) is True
    assert pm.add_profile("workshop", "", "windows", tags=["other"]) is True
    found = [p.name for p in pm.find_by_tag("work")]
    assert found == ["worker"]
    # ...while the free-text search box stays a substring search.
    assert {p.name for p in pm.search(query="work")} == {"worker", "net", "workshop"}


def test_on_tag_sets_exact_tag_filter_not_search_query():
    from src.ui.handlers import AppHandlers
    from src.ui.state import AppState

    state = AppState()
    state.search_query = "old"
    calls: list[str] = []
    refs = types.SimpleNamespace(search_field=types.SimpleNamespace(value=""))
    handlers = AppHandlers(
        None,  # pm (unused by on_tag)
        None,  # bl
        None,  # ps
        state,
        lambda: object(),
        lambda: refs,
        lambda msg: None,
        lambda: calls.append("refresh"),
        lambda: ([], [], 1),
    )
    handlers.on_tag("Work")
    assert state.tag_filter == "work"
    assert state.search_query == ""
    assert refs.search_field.value == "Work"
    assert calls == ["refresh"]


# --- Fix 1 + Fix 5 (panel) + Fix 6: static panel checks ----------------------


def test_panel_btn_ink_uses_dark_fill_not_pale_ink_token():
    css = PANEL.read_text(encoding="utf-8")
    match = re.search(r"\.btn-ink\s*\{[^}]*\}", css)
    assert match, ".btn-ink rule missing from panel"
    rule = match.group(0)
    assert "#2B3442" in rule, rule
    assert "var(--ink)" not in rule, rule
    assert "#fff" in rule


def test_panel_tag_chip_uses_exact_tag_filter():
    js = PANEL.read_text(encoding="utf-8")
    # Chip click fetches the exact server-side ?tag= filter ...
    assert "/profiles?tag=" in js
    assert "tagFilter = tag" in js
    # ... and the client-side guard is an exact (===) tag comparison,
    # not a substring includes().
    assert "t.toLowerCase() === tag" in js
    # Free-text typing clears the tag filter; the search box itself is
    # still wired to render (substring search, unchanged).
    assert 'tagFilter = ""; refresh()' in js


def test_panel_notes_saved_verbatim_without_trim():
    js = PANEL.read_text(encoding="utf-8")
    assert "notes: notes.value," in js
    assert "notes.value.trim()" not in js


def test_design_button_ink_spec_no_longer_uses_ink_token():
    design = (REPO / "DESIGN.md").read_text(encoding="utf-8")
    match = re.search(r"button-ink:\s*\n\s*backgroundColor:\s*\"([^\"]+)\"", design)
    assert match, "button-ink spec missing from DESIGN.md"
    assert match.group(1) != "{colors.ink}", "DESIGN.md still specs the pale ink token"
    assert "ink-button" in match.group(1)


# --- Fix 2: vault is documented ----------------------------------------------


def test_vault_documented_in_readmes_and_changelog():
    for path, terms in (
        (REPO / "README.md", ("AES-256-GCM", "argon2id", "423", "unrecoverable")),
        (REPO / "README.vi.md", ("AES-256-GCM", "argon2id", "423")),
        (REPO / "CHANGELOG.md", ("AES-256-GCM", "argon2id", "423")),
    ):
        text = path.read_text(encoding="utf-8")
        assert "Vault" in text, f"no vault section in {path.name}"
        for term in terms:
            assert term in text, f"{term!r} missing from {path.name}"
    vi = (REPO / "README.vi.md").read_text(encoding="utf-8")
    assert "không thể khôi phục" in vi
    assert "Cookie" in vi
