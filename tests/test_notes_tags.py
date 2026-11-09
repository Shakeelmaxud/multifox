"""Notes/tags per profile (MultiFox feature 1).

Covers the Profile model defaults/normalization, ProfileManager load/save
(including old profiles.json files without the fields), the search helpers,
and the create/patch/list API surface.
"""

import json
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.models.profile import (
    MAX_TAG_LENGTH,
    MAX_TAGS_PER_PROFILE,
    Profile,
    normalize_tags,
    validate_notes,
    validate_tags,
)


@pytest.fixture()
def manager_in_tmp(tmp_path, monkeypatch):
    """Return a ProfileManager whose DATA_DIR and PROFILES_FILE live in tmp_path."""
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

    return ProfileManager(), tmp_path


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """TestClient serving only the profiles router, backed by a real manager."""
    import src.services.profile.manager as manager_module
    from src.api.routes.profiles import router as profiles_router

    monkeypatch.setattr(manager_module, "PROFILES_FILE", str(tmp_path / "profiles.json"))
    monkeypatch.setattr(manager_module, "DATA_DIR", str(tmp_path / "data"))
    app = FastAPI()
    app.state.container = types.SimpleNamespace(
        profile_manager=manager_module.ProfileManager(),
        browser_launcher=types.SimpleNamespace(is_running=lambda name: False),
        event_bus=types.SimpleNamespace(emit=lambda: None),
    )
    app.include_router(profiles_router)
    return TestClient(app)


# ---------------------------------------------------------------------------
# Model: defaults, normalization, validation
# ---------------------------------------------------------------------------


class TestProfileModel:
    def test_defaults_are_empty(self):
        p = Profile(name="a")
        assert p.notes == ""
        assert p.tags == []

    def test_to_dict_includes_notes_and_tags(self):
        p = Profile(name="a", notes="for shopping", tags=["work", "shop"])
        d = p.to_dict()
        assert d["notes"] == "for shopping"
        assert d["tags"] == ["work", "shop"]

    def test_post_init_normalizes_tags(self):
        p = Profile(name="a", tags=[" Work ", "WORK", "", "shop", "shop"])
        assert p.tags == ["work", "shop"]

    def test_post_init_coerces_bad_notes(self):
        p = Profile(name="a", notes=None)  # type: ignore[arg-type]
        assert p.notes == ""


class TestNormalizeTags:
    def test_strip_lower_dedupe(self):
        assert normalize_tags([" Work ", "WORK", "shop", "  ", "shop"]) == ["work", "shop"]

    def test_non_list_is_empty(self):
        assert normalize_tags(None) == []
        assert normalize_tags("work") == []

    def test_non_strings_skipped(self):
        assert normalize_tags(["work", 7, None]) == ["work"]


class TestValidateTags:
    def test_valid(self):
        assert validate_tags(["work", "shop"])[0] is True

    def test_too_many(self):
        tags = [f"t{i}" for i in range(MAX_TAGS_PER_PROFILE + 1)]
        ok, msg = validate_tags(tags)
        assert ok is False
        assert str(MAX_TAGS_PER_PROFILE) in msg

    def test_too_long(self):
        ok, msg = validate_tags(["x" * (MAX_TAG_LENGTH + 1)])
        assert ok is False
        assert str(MAX_TAG_LENGTH) in msg

    def test_exact_limits_pass(self):
        tags = ["x" * MAX_TAG_LENGTH] + [f"t{i}" for i in range(MAX_TAGS_PER_PROFILE - 1)]
        assert validate_tags(tags)[0] is True


class TestValidateNotes:
    def test_too_long(self):
        ok, msg = validate_notes("x" * 2001)
        assert ok is False

    def test_exact_limit_passes(self):
        assert validate_notes("x" * 2000)[0] is True


# ---------------------------------------------------------------------------
# Manager: add / load / save / update
# ---------------------------------------------------------------------------


class TestManagerNotesTags:
    def test_add_defaults(self, manager_in_tmp):
        pm, _ = manager_in_tmp
        assert pm.add_profile("a", "", "windows") is True
        assert pm.profiles["a"].notes == ""
        assert pm.profiles["a"].tags == []

    def test_add_with_notes_and_tags_persists(self, manager_in_tmp):
        pm, tmp_path = manager_in_tmp
        assert (
            pm.add_profile("a", "", "windows", notes="for shopping", tags=["Work", " SHOP "])
            is True
        )
        data = json.loads((tmp_path / "profiles.json").read_text())
        assert data["a"]["notes"] == "for shopping"
        assert data["a"]["tags"] == ["work", "shop"]

    def test_add_rejects_too_many_tags(self, manager_in_tmp):
        pm, tmp_path = manager_in_tmp
        tags = [f"t{i}" for i in range(MAX_TAGS_PER_PROFILE + 1)]
        assert pm.add_profile("a", "", "windows", tags=tags) is False
        assert "a" not in pm.profiles
        assert not (tmp_path / "profiles.json").exists()

    def test_add_rejects_long_tag(self, manager_in_tmp):
        pm, _ = manager_in_tmp
        assert pm.add_profile("a", "", "windows", tags=["x" * (MAX_TAG_LENGTH + 1)]) is False
        assert "a" not in pm.profiles

    def test_add_rejects_long_notes(self, manager_in_tmp):
        pm, _ = manager_in_tmp
        assert pm.add_profile("a", "", "windows", notes="x" * 2001) is False
        assert "a" not in pm.profiles

    def test_old_json_without_fields_loads_with_defaults(self, manager_in_tmp):
        pm, tmp_path = manager_in_tmp
        # Simulate a profiles.json written before notes/tags existed.
        (tmp_path / "profiles.json").write_text(
            json.dumps(
                {
                    "old": {
                        "name": "old",
                        "proxy": None,
                        "os_type": "windows",
                        "timezone": None,
                        "locale": None,
                        "engine": "camoufox",
                    }
                }
            ),
            encoding="utf-8",
        )
        import src.services.profile.manager as mgr_mod

        pm2 = mgr_mod.ProfileManager()
        assert pm2.profiles["old"].notes == ""
        assert pm2.profiles["old"].tags == []

    def test_reload_round_trip(self, manager_in_tmp):
        pm, tmp_path = manager_in_tmp
        pm.add_profile("a", "", "windows", notes="hello", tags=["work"])
        import src.services.profile.manager as mgr_mod

        pm2 = mgr_mod.ProfileManager()
        assert pm2.profiles["a"].notes == "hello"
        assert pm2.profiles["a"].tags == ["work"]

    def test_update_sets_notes_and_tags(self, manager_in_tmp):
        pm, _ = manager_in_tmp
        pm.add_profile("a", "", "windows")
        assert pm.update_profile("a", "a", "", "windows", new_notes="n", new_tags=["X"]) is True
        assert pm.profiles["a"].notes == "n"
        assert pm.profiles["a"].tags == ["x"]

    def test_update_keeps_notes_and_tags_when_not_supplied(self, manager_in_tmp):
        pm, _ = manager_in_tmp
        pm.add_profile("a", "", "windows", notes="keep", tags=["keep"])
        assert pm.update_profile("a", "a", "", "linux") is True
        assert pm.profiles["a"].notes == "keep"
        assert pm.profiles["a"].tags == ["keep"]

    def test_update_clears_with_empty_values(self, manager_in_tmp):
        pm, _ = manager_in_tmp
        pm.add_profile("a", "", "windows", notes="n", tags=["x"])
        assert pm.update_profile("a", "a", "", "windows", new_notes="", new_tags=[]) is True
        assert pm.profiles["a"].notes == ""
        assert pm.profiles["a"].tags == []

    def test_update_rejects_invalid_tags(self, manager_in_tmp):
        pm, _ = manager_in_tmp
        pm.add_profile("a", "", "windows", notes="keep", tags=["keep"])
        tags = [f"t{i}" for i in range(MAX_TAGS_PER_PROFILE + 1)]
        assert pm.update_profile("a", "a", "", "windows", new_tags=tags) is False
        assert pm.profiles["a"].tags == ["keep"]


# ---------------------------------------------------------------------------
# Manager: search / find_by_tag
# ---------------------------------------------------------------------------


@pytest.fixture()
def seeded_manager(manager_in_tmp):
    pm, tmp_path = manager_in_tmp
    pm.add_profile("shop", "", "windows", notes="Amazon orders", tags=["shopping", "work"])
    pm.add_profile("bank", "", "windows", notes="Monthly bills", tags=["finance"])
    pm.add_profile("plain", "", "windows")
    return pm


class TestSearch:
    def test_find_by_tag(self, seeded_manager):
        assert [p.name for p in seeded_manager.find_by_tag("shopping")] == ["shop"]

    def test_find_by_tag_case_insensitive(self, seeded_manager):
        assert [p.name for p in seeded_manager.find_by_tag("  SHOPPING ")] == ["shop"]

    def test_find_by_tag_no_match(self, seeded_manager):
        assert seeded_manager.find_by_tag("nope") == []

    def test_search_by_notes_substring(self, seeded_manager):
        assert [p.name for p in seeded_manager.search(query="bills")] == ["bank"]

    def test_search_by_name_substring(self, seeded_manager):
        assert [p.name for p in seeded_manager.search(query="sho")] == ["shop"]

    def test_search_query_matches_tag_substring(self, seeded_manager):
        assert [p.name for p in seeded_manager.search(query="shop")] == ["shop"]

    def test_search_case_insensitive(self, seeded_manager):
        assert [p.name for p in seeded_manager.search(query="AMAZON")] == ["shop"]

    def test_search_tag_and_query_combine(self, seeded_manager):
        assert seeded_manager.search(tag="work", query="bills") == []
        assert [p.name for p in seeded_manager.search(tag="work", query="amazon")] == ["shop"]

    def test_search_no_filters_lists_all(self, seeded_manager):
        assert [p.name for p in seeded_manager.search()] == ["shop", "bank", "plain"]


# ---------------------------------------------------------------------------
# API: create / patch / list with tag and q
# ---------------------------------------------------------------------------


class TestApiNotesTags:
    def test_create_returns_notes_and_tags(self, client):
        r = client.post(
            "/profiles",
            json={"name": "a", "notes": "for shopping", "tags": [" Work ", "SHOP"]},
        )
        assert r.status_code == 201
        assert r.json()["notes"] == "for shopping"
        assert r.json()["tags"] == ["work", "shop"]

    def test_create_defaults_empty(self, client):
        r = client.post("/profiles", json={"name": "a"})
        assert r.status_code == 201
        assert r.json()["notes"] == ""
        assert r.json()["tags"] == []

    def test_create_rejects_too_many_tags(self, client):
        tags = [f"t{i}" for i in range(MAX_TAGS_PER_PROFILE + 1)]
        r = client.post("/profiles", json={"name": "a", "tags": tags})
        assert r.status_code == 400

    def test_create_rejects_long_tag(self, client):
        r = client.post("/profiles", json={"name": "a", "tags": ["x" * (MAX_TAG_LENGTH + 1)]})
        assert r.status_code == 400

    def test_create_rejects_long_notes(self, client):
        r = client.post("/profiles", json={"name": "a", "notes": "x" * 2001})
        assert r.status_code == 400

    def test_patch_updates_notes_and_tags(self, client):
        client.post("/profiles", json={"name": "a"})
        r = client.patch("/profiles/a", json={"notes": "updated", "tags": ["New"]})
        assert r.status_code == 200
        assert r.json()["notes"] == "updated"
        assert r.json()["tags"] == ["new"]

    def test_patch_without_notes_tags_keeps_them(self, client):
        client.post("/profiles", json={"name": "a", "notes": "keep", "tags": ["keep"]})
        r = client.patch("/profiles/a", json={"os_type": "linux"})
        assert r.status_code == 200
        assert r.json()["notes"] == "keep"
        assert r.json()["tags"] == ["keep"]

    def test_patch_clears_with_empty_values(self, client):
        client.post("/profiles", json={"name": "a", "notes": "n", "tags": ["x"]})
        r = client.patch("/profiles/a", json={"notes": "", "tags": []})
        assert r.status_code == 200
        assert r.json()["notes"] == ""
        assert r.json()["tags"] == []

    def test_patch_rejects_invalid_tags(self, client):
        client.post("/profiles", json={"name": "a", "tags": ["keep"]})
        tags = [f"t{i}" for i in range(MAX_TAGS_PER_PROFILE + 1)]
        r = client.patch("/profiles/a", json={"tags": tags})
        assert r.status_code == 400
        assert client.get("/profiles/a").json()["tags"] == ["keep"]

    def test_list_filter_by_tag(self, client):
        client.post("/profiles", json={"name": "a", "tags": ["work"]})
        client.post("/profiles", json={"name": "b", "tags": ["finance"]})
        r = client.get("/profiles", params={"tag": "WORK"})
        assert r.status_code == 200
        assert [p["name"] for p in r.json()["profiles"]] == ["a"]
        assert r.json()["total"] == 1

    def test_list_filter_by_query(self, client):
        client.post("/profiles", json={"name": "shop", "notes": "Amazon orders"})
        client.post("/profiles", json={"name": "bank", "notes": "Monthly bills"})
        r = client.get("/profiles", params={"q": "amazon"})
        assert [p["name"] for p in r.json()["profiles"]] == ["shop"]
        r = client.get("/profiles", params={"q": "bills"})
        assert [p["name"] for p in r.json()["profiles"]] == ["bank"]

    def test_list_filter_tag_and_query(self, client):
        client.post("/profiles", json={"name": "a", "notes": "x", "tags": ["work"]})
        client.post("/profiles", json={"name": "b", "notes": "x", "tags": ["work"]})
        r = client.get("/profiles", params={"tag": "work", "q": "b"})
        assert [p["name"] for p in r.json()["profiles"]] == ["b"]

    def test_list_no_filter_returns_all(self, client):
        client.post("/profiles", json={"name": "a"})
        client.post("/profiles", json={"name": "b"})
        r = client.get("/profiles")
        assert r.json()["total"] == 2


# ---------------------------------------------------------------------------
# Transfer: export/import round-trip keeps notes/tags
# ---------------------------------------------------------------------------


class TestTransferRoundTrip:
    def test_export_import_keeps_notes_tags(self, manager_in_tmp, tmp_path):
        pm, _ = manager_in_tmp
        pm.add_profile("a", "", "windows", notes="for shopping", tags=["work"])
        export_dir = tmp_path / "exports"
        export_dir.mkdir()
        ok, zip_path = pm.export_profile("a", str(export_dir), include_data=False)
        assert ok is True
        assert pm.delete_profile("a") is True
        ok, name = pm.import_profile(zip_path)
        assert ok is True
        assert name == "a"
        assert pm.profiles["a"].notes == "for shopping"
        assert pm.profiles["a"].tags == ["work"]
