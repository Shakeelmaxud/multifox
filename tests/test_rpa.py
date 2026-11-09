"""Unit tests for the RPA template system (no real browser, no network).

Covers template validation (good + bad), built-in templates, the on-disk
store, the runner's step order / stop-on-error / run log, and the API
routes wired to a fake launcher and a fake profile manager.
"""

import base64
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.dependencies import get_browser_launcher, get_profile_manager
from src.api.routes import rpa_router
from src.models.profile import Profile
from src.services.automation.runner import RunnerError, TemplateRunner
from src.services.automation.templates import (
    BUILTIN_TEMPLATES,
    TemplateStore,
    TemplateValidationError,
    get_builtin_template,
    list_builtin_templates,
    validate_template,
)
from src.services.browser.launcher import BrowserControlError

TINY_PNG_B64 = base64.b64encode(b"\x89PNG\r\n\x1a\nfake-png-bytes").decode()


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeLauncher:
    """Records control calls; optionally fails one action."""

    def __init__(self, running: bool = True):
        self.running = running
        self.calls: list[tuple[str, str, dict]] = []
        self.fail_on: dict[str, Exception] = {}

    def is_running(self, profile_name: str) -> bool:
        return self.running

    def control(self, profile_name, action, params=None, timeout=60):
        params = params or {}
        self.calls.append((profile_name, action, params))
        if action in self.fail_on:
            raise self.fail_on[action]
        if action == "screenshot":
            return {"url": "https://example.com", "title": "Example", "png_base64": TINY_PNG_B64}
        if action == "evaluate":
            return {"result": 800}
        return {"url": "https://example.com", "title": "Example"}


class FakeProfileManager:
    def __init__(self, names=("work",)):
        self.profiles = {name: Profile(name=name) for name in names}


def make_client(launcher, tmp_path, monkeypatch):
    """A TestClient serving only the RPA router, with a fake launcher/PM.

    The store and the runner read DATA_DIR, so point it at tmp_path.
    """
    import src.services.automation.runner as runner_mod
    import src.services.automation.templates as templates_mod

    monkeypatch.setattr(templates_mod, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(runner_mod, "DATA_DIR", str(tmp_path))

    app = FastAPI()
    app.include_router(rpa_router)
    app.dependency_overrides[get_browser_launcher] = lambda: launcher
    app.dependency_overrides[get_profile_manager] = lambda: FakeProfileManager()
    return TestClient(app, raise_server_exceptions=False)


GOOD_TEMPLATE = {
    "name": "my-flow",
    "description": "A good template.",
    "steps": [
        {"type": "navigate", "url": "example.com"},
        {"type": "wait", "seconds": 0.1},
        {"type": "wait_for", "selector": "body"},
        {"type": "click", "selector": "button"},
        {"type": "type", "selector": "input", "text": "hello", "submit": True},
        {"type": "press", "key": "Enter"},
        {"type": "scroll", "pixels": 800},
        {"type": "screenshot"},
        {"type": "evaluate", "script": "document.title"},
    ],
}


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_validate_good_template_fills_defaults():
    template = validate_template(GOOD_TEMPLATE)
    assert template["name"] == "my-flow"
    # "example.com" is normalised to https:// by the URL allow-list.
    assert template["steps"][0] == {
        "type": "navigate",
        "url": "https://example.com",
        "wait_until": "load",
    }
    assert template["steps"][2] == {"type": "wait_for", "selector": "body", "timeout": 15_000}
    assert template["steps"][4]["clear"] is True
    assert template["steps"][4]["submit"] is True
    assert template["steps"][7] == {"type": "screenshot", "full_page": False}
    assert template["steps"][5] == {"type": "press", "key": "Enter", "selector": None}


@pytest.mark.parametrize(
    "bad_step",
    [
        {"type": "teleport", "url": "https://example.com"},  # unknown type
        {"url": "https://example.com"},  # missing type
        {"type": "navigate"},  # missing required url
        {"type": "navigate", "url": "javascript:alert(1)"},
        {"type": "navigate", "url": "file:///etc/passwd"},
        {"type": "navigate", "url": "about:config"},
        {"type": "navigate", "url": "data:text/html,<script>alert(1)</script>"},
        {"type": "navigate", "url": "https://example.com", "evil": 1},  # unknown field
        {"type": "navigate", "url": "https://example.com", "wait_until": "whenever"},
        {"type": "wait", "seconds": "two"},
        {"type": "wait", "seconds": 0},
        {"type": "wait", "seconds": 301},
        {"type": "wait", "seconds": True},  # bool is not a number here
        {"type": "click", "selector": ""},
        {"type": "click", "selector": "a", "timeout": 50},
        {"type": "type", "selector": "input", "text": 42},
        {"type": "type", "selector": "input", "text": "x", "clear": "yes"},
        {"type": "scroll", "pixels": 1.5},
        {"type": "scroll", "pixels": True},
        {"type": "scroll", "pixels": 200_000},
        {"type": "press", "key": ""},
        {"type": "evaluate", "script": ""},
        {"type": "screenshot", "full_page": "yes"},
        "not-a-dict",
    ],
)
def test_validate_bad_steps_rejected(bad_step):
    with pytest.raises(TemplateValidationError):
        validate_template({"name": "bad", "steps": [bad_step]})


@pytest.mark.parametrize(
    "bad_doc",
    [
        {"steps": [{"type": "wait", "seconds": 1}]},  # no name
        {"name": "x"},  # no steps
        {"name": "x", "steps": []},  # empty steps
        {"name": "x", "steps": "not-a-list"},
        {"name": "x", "steps": [{"type": "wait", "seconds": 1}], "surprise": 1},
        {"name": "has/slash", "steps": [{"type": "wait", "seconds": 1}]},
        {"name": "../escape", "steps": [{"type": "wait", "seconds": 1}]},
        {"name": "", "steps": [{"type": "wait", "seconds": 1}]},
        {"name": "x" * 65, "steps": [{"type": "wait", "seconds": 1}]},
        {"name": "x", "description": 5, "steps": [{"type": "wait", "seconds": 1}]},
        "not-a-dict",
    ],
)
def test_validate_bad_documents_rejected(bad_doc):
    with pytest.raises(TemplateValidationError):
        validate_template(bad_doc)


def test_validate_rejects_more_than_100_steps():
    with pytest.raises(TemplateValidationError):
        validate_template({"name": "long", "steps": [{"type": "wait", "seconds": 0.1}] * 101})


# ---------------------------------------------------------------------------
# Built-in templates
# ---------------------------------------------------------------------------


def test_builtin_templates_load_and_validate():
    builtins = list_builtin_templates()
    # The original 4 must always be present; the catalogue grows over time
    # (24 more added 9 Nov 2026), so assert a superset, not an exact set.
    assert {
        "open-site-and-scroll",
        "search-duckduckgo",
        "open-site-and-screenshot",
        "open-site-full-page-screenshot",
    } <= {t["name"] for t in builtins}
    assert len(builtins) == 28
    for template in builtins:
        assert template["builtin"] is True
        # Re-validating the already-normalised form must be a no-op
        # (minus the "builtin" metadata key, which is not part of the doc).
        document = {k: v for k, v in template.items() if k != "builtin"}
        assert validate_template(document) == document
    assert len(BUILTIN_TEMPLATES) == len(builtins)
    assert get_builtin_template("open-site-and-scroll") is not None
    assert get_builtin_template("no-such-template") is None


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


def test_store_roundtrip(tmp_path):
    store = TemplateStore(tmp_path / "rpa_templates")
    assert store.get_template("my-flow") is None
    saved = store.save_template(GOOD_TEMPLATE)
    assert saved["builtin"] is False
    assert saved["name"] == "my-flow"
    assert (tmp_path / "rpa_templates" / "my-flow.json").is_file()

    fetched = store.get_template("my-flow")
    assert fetched["steps"] == saved["steps"]
    assert fetched["builtin"] is False

    names = {t["name"] for t in store.list_templates()}
    assert "my-flow" in names
    assert "open-site-and-scroll" in names  # built-ins are listed too

    # Re-saving replaces the stored file.
    updated = dict(GOOD_TEMPLATE, description="v2")
    store.save_template(updated)
    assert store.get_template("my-flow")["description"] == "v2"

    assert store.delete_template("my-flow") is True
    assert store.get_template("my-flow") is None
    assert store.delete_template("my-flow") is False


def test_store_skips_corrupt_user_file(tmp_path):
    templates_dir = tmp_path / "rpa_templates"
    templates_dir.mkdir()
    (templates_dir / "broken.json").write_text("{not json", encoding="utf-8")
    store = TemplateStore(templates_dir)
    assert all(t["name"] != "broken" for t in store.list_templates())


def test_store_protects_builtins(tmp_path):
    store = TemplateStore(tmp_path / "rpa_templates")
    with pytest.raises(TemplateValidationError, match="built-in"):
        store.save_template(
            {"name": "open-site-and-scroll", "steps": [{"type": "wait", "seconds": 1}]}
        )
    with pytest.raises(TemplateValidationError, match="built-in"):
        store.delete_template("open-site-and-scroll")
    assert store.get_template("open-site-and-scroll")["builtin"] is True


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def test_runner_executes_steps_in_order(tmp_path):
    launcher = FakeLauncher()
    runner = TemplateRunner(
        launcher,
        screenshots_dir=tmp_path / "shots",
        runs_dir=tmp_path / "runs",
    )
    log = runner.run(GOOD_TEMPLATE, "work")
    assert log["status"] == "completed"
    assert log["template"] == "my-flow"
    assert log["profile"] == "work"
    assert log["error"] is None
    assert [s["status"] for s in log["steps"]] == ["ok"] * len(GOOD_TEMPLATE["steps"])
    assert all(s["elapsed_ms"] >= 0 for s in log["steps"])

    actions = [call[1] for call in launcher.calls]
    assert actions == [
        "navigate",
        "wait_for",
        "click",
        "type",
        "press",
        "evaluate",  # scroll
        "screenshot",
        "evaluate",
    ]
    # The plain "wait" step is a local sleep: no control call for it.
    assert len(launcher.calls) == len(GOOD_TEMPLATE["steps"]) - 1

    navigate_params = launcher.calls[0][2]
    assert navigate_params == {"url": "https://example.com", "wait_until": "load"}
    type_params = [c[2] for c in launcher.calls if c[1] == "type"][0]
    assert type_params["submit"] is True and type_params["text"] == "hello"
    scroll_params = [c[2] for c in launcher.calls if c[1] == "evaluate"][0]
    assert "window.scrollBy(0, 800)" in scroll_params["script"]


def test_runner_stop_on_error_and_log(tmp_path):
    launcher = FakeLauncher()
    launcher.fail_on["click"] = BrowserControlError("no such element", status=422)
    runner = TemplateRunner(
        launcher,
        screenshots_dir=tmp_path / "shots",
        runs_dir=tmp_path / "runs",
    )
    log = runner.run(GOOD_TEMPLATE, "work")
    assert log["status"] == "failed"
    assert "no such element" in log["error"]
    statuses = [(s["type"], s["status"]) for s in log["steps"]]
    assert statuses[3] == ("click", "failed")
    assert all(status == "skipped" for _, status in statuses[4:])
    assert all(status == "ok" for _, status in statuses[:3])
    failed_step = log["steps"][3]
    assert "no such element" in failed_step["error"]
    assert failed_step["elapsed_ms"] >= 0
    # Nothing after the failing click was attempted.
    assert [c[1] for c in launcher.calls] == ["navigate", "wait_for", "click"]


def test_runner_refuses_stopped_profile(tmp_path):
    launcher = FakeLauncher(running=False)
    runner = TemplateRunner(
        launcher,
        screenshots_dir=tmp_path / "shots",
        runs_dir=tmp_path / "runs",
    )
    with pytest.raises(RunnerError, match="not running"):
        runner.run(GOOD_TEMPLATE, "work")
    assert launcher.calls == []


def test_runner_screenshot_step_saves_file(tmp_path):
    launcher = FakeLauncher()
    runner = TemplateRunner(
        launcher,
        screenshots_dir=tmp_path / "shots",
        runs_dir=tmp_path / "runs",
    )
    template = {
        "name": "shot",
        "steps": [{"type": "screenshot"}],
    }
    log = runner.run(template, "work")
    assert log["status"] == "completed"
    result = log["steps"][0]["result"]
    assert result["path"].endswith(".png")
    assert "png_base64" not in json.dumps(log)  # logs stay small
    saved = (tmp_path / "shots" / f"{log['run_id']}_step0.png").read_bytes()
    assert saved == base64.b64decode(TINY_PNG_B64)


def test_runner_wait_step_actually_waits(tmp_path):
    launcher = FakeLauncher()
    runner = TemplateRunner(
        launcher,
        screenshots_dir=tmp_path / "shots",
        runs_dir=tmp_path / "runs",
    )
    log = runner.run(
        {"name": "nap", "steps": [{"type": "wait", "seconds": 0.2}]},
        "work",
    )
    assert log["steps"][0]["status"] == "ok"
    assert log["steps"][0]["elapsed_ms"] >= 150


def test_run_log_is_persisted_and_readable(tmp_path):
    launcher = FakeLauncher()
    runner = TemplateRunner(
        launcher,
        screenshots_dir=tmp_path / "shots",
        runs_dir=tmp_path / "runs",
    )
    log = runner.run(GOOD_TEMPLATE, "work")
    assert (tmp_path / "runs" / f"{log['run_id']}.json").is_file()
    assert runner.get_run(log["run_id"]) == log
    assert runner.get_run("does-not-exist") is None
    assert runner.get_run("../escape") is None
    summaries = runner.list_runs()
    assert len(summaries) == 1
    assert summaries[0]["run_id"] == log["run_id"]
    assert summaries[0]["status"] == "completed"
    assert summaries[0]["template"] == "my-flow"


def test_runner_rejects_invalid_template_before_any_call(tmp_path):
    launcher = FakeLauncher()
    runner = TemplateRunner(
        launcher,
        screenshots_dir=tmp_path / "shots",
        runs_dir=tmp_path / "runs",
    )
    with pytest.raises(TemplateValidationError):
        runner.run({"name": "bad", "steps": [{"type": "nope"}]}, "work")
    assert launcher.calls == []


# ---------------------------------------------------------------------------
# API routes
# ---------------------------------------------------------------------------


def test_api_list_and_get_builtin(tmp_path, monkeypatch):
    client = make_client(FakeLauncher(), tmp_path, monkeypatch)
    response = client.get("/rpa/templates")
    assert response.status_code == 200
    names = {t["name"] for t in response.json()["templates"]}
    assert "open-site-and-scroll" in names

    response = client.get("/rpa/templates/open-site-and-scroll")
    assert response.status_code == 200
    assert response.json()["builtin"] is True
    assert response.json()["steps"][0]["type"] == "navigate"

    assert client.get("/rpa/templates/nope").status_code == 404


def test_api_create_validation_and_delete(tmp_path, monkeypatch):
    client = make_client(FakeLauncher(), tmp_path, monkeypatch)
    bad = {"name": "x", "steps": [{"type": "teleport"}]}
    assert client.post("/rpa/templates", json=bad).status_code == 400
    bad_url = {
        "name": "x",
        "steps": [{"type": "navigate", "url": "javascript:alert(1)"}],
    }
    assert client.post("/rpa/templates", json=bad_url).status_code == 400
    extra = {"name": "x", "steps": [], "extra": 1}
    # An unknown top-level body field is a FastAPI body-shape error (422);
    # template/step validation errors are 400 (see the cases above).
    assert client.post("/rpa/templates", json=extra).status_code == 422

    response = client.post("/rpa/templates", json=GOOD_TEMPLATE)
    assert response.status_code == 201
    assert response.json()["name"] == "my-flow"

    # Built-ins cannot be overwritten or deleted.
    assert (
        client.post(
            "/rpa/templates",
            json={"name": "open-site-and-scroll", "steps": [{"type": "wait", "seconds": 1}]},
        ).status_code
        == 400
    )
    assert client.delete("/rpa/templates/open-site-and-scroll").status_code == 400

    assert client.delete("/rpa/templates/my-flow").status_code == 200
    assert client.delete("/rpa/templates/my-flow").status_code == 404


def test_api_run_success_and_log(tmp_path, monkeypatch):
    launcher = FakeLauncher()
    client = make_client(launcher, tmp_path, monkeypatch)
    client.post("/rpa/templates", json=GOOD_TEMPLATE)
    response = client.post("/rpa/templates/my-flow/run", json={"profile": "work"})
    assert response.status_code == 200
    log = response.json()
    assert log["status"] == "completed"
    assert len(log["steps"]) == len(GOOD_TEMPLATE["steps"])

    run_id = log["run_id"]
    assert client.get(f"/rpa/runs/{run_id}").status_code == 200
    assert client.get("/rpa/runs/nope").status_code == 404
    assert client.get("/rpa/runs").json()["runs"][0]["run_id"] == run_id


def test_api_run_errors(tmp_path, monkeypatch):
    launcher = FakeLauncher()
    client = make_client(launcher, tmp_path, monkeypatch)
    client.post("/rpa/templates", json=GOOD_TEMPLATE)

    assert client.post("/rpa/templates/nope/run", json={"profile": "work"}).status_code == 404
    assert client.post("/rpa/templates/my-flow/run", json={"profile": "ghost"}).status_code == 404

    stopped = FakeLauncher(running=False)
    stopped_client = make_client(stopped, tmp_path, monkeypatch)
    stopped_client.post("/rpa/templates", json=GOOD_TEMPLATE)
    response = stopped_client.post("/rpa/templates/my-flow/run", json={"profile": "work"})
    assert response.status_code == 409

    failing = FakeLauncher()
    failing.fail_on["click"] = BrowserControlError("no such element", status=422)
    failing_client = make_client(failing, tmp_path, monkeypatch)
    failing_client.post("/rpa/templates", json=GOOD_TEMPLATE)
    response = failing_client.post("/rpa/templates/my-flow/run", json={"profile": "work"})
    assert response.status_code == 422
    log = response.json()["detail"]
    assert log["status"] == "failed"
    assert log["steps"][3]["status"] == "failed"
