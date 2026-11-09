"""Unit tests for the fingerprint leak test (service + API route).

No real browser and no network: every test drives a FakeLauncher that
mimics the shape of ``IBrowserLauncher.control`` results.
"""

from __future__ import annotations

import itertools
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.dependencies import get_browser_launcher, get_profile_manager
from src.api.routes.leaktest import router as leaktest_router
from src.services.browser.launcher import BrowserControlError
from src.services.browser.leaktest import (
    DEFAULT_SITE,
    LEAK_TEST_SITES,
    LeakTestError,
    LeakTestService,
    LeakTestSite,
    SignalSpec,
    list_sites,
)

# Fake page text the "site" reports; the service must return it verbatim.
FAKE_PAGE_TEXT = (
    "PixelScan\nYour browser fingerprint looks consistent.\nNo leaks detected in this sample."
)
FAKE_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


class FakeLauncher:
    """Mimics IBrowserLauncher.control/is_running with scripted answers."""

    def __init__(
        self,
        *,
        running=True,
        nav_error=None,
        nav_title="PixelScan",
        text=FAKE_PAGE_TEXT,
        text_error=None,
        ready_states=None,
        body_lengths=None,
        signals=None,
        signals_error=None,
        screenshot_b64=FAKE_PNG,
        screenshot_error=None,
    ):
        self.running = running
        self.calls: list[tuple] = []
        self._nav_error = nav_error
        self._nav_title = nav_title
        self._text = text
        self._text_error = text_error
        self._ready = iter(ready_states if ready_states is not None else ["complete"])
        self._lengths = iter(body_lengths if body_lengths is not None else [120, 120])
        self._signals = signals
        self._signals_error = signals_error
        self._screenshot_b64 = screenshot_b64
        self._screenshot_error = screenshot_error

    def is_running(self, name):
        return self.running

    def control(self, name, action, params=None, timeout=60):
        params = params or {}
        self.calls.append((name, action, params, timeout))
        if action == "navigate":
            if self._nav_error is not None:
                raise self._nav_error
            return {"url": params["url"], "title": self._nav_title}
        if action == "evaluate":
            script = params.get("script", "")
            if "readyState" in script:
                return {"result": next(self._ready, "complete")}
            if "innerText.length" in script:
                return {"result": next(self._lengths, 120)}
            if self._signals_error is not None:
                raise self._signals_error
            return {"result": self._signals}
        if action == "text":
            if self._text_error is not None:
                raise self._text_error
            return {"text": self._text, "truncated": False}
        if action == "screenshot":
            if self._screenshot_error is not None:
                raise self._screenshot_error
            return {
                "url": "https://pixelscan.net",
                "title": self._nav_title,
                "png_base64": self._screenshot_b64,
            }
        raise AssertionError(f"unexpected action {action!r}")


def make_service(launcher, **kwargs):
    kwargs.setdefault("sleep", lambda s: None)
    kwargs.setdefault("poll_interval_s", 0.01)
    return LeakTestService(launcher, **kwargs)


PIXELSCAN_SIGNALS = {
    "verdict": {"selector": "[class*='verdict']", "text": "Consistent"},
    "score": {"selector": "[class*='score']", "text": "92 / 100"},
}
IPHEY_SIGNALS = {
    "trust_score": {"selector": "[class*='trust']", "text": "Trust score: 88"},
    "verdict": {"selector": "[class*='verdict']", "text": "Passed"},
}


# ---------------------------------------------------------------------------
# Catalogue
# ---------------------------------------------------------------------------


def test_default_site_is_pixelscan_and_both_sites_listed():
    assert DEFAULT_SITE == "pixelscan"
    sites = list_sites()
    assert [s["key"] for s in sites] == ["pixelscan", "iphey"]
    # Wave-4 fix A: the scan runs on /fingerprint-check, not the landing page.
    assert sites[0]["url"] == "https://pixelscan.net/fingerprint-check"
    assert sites[1]["url"] == "https://iphey.com"
    assert LEAK_TEST_SITES["pixelscan"].url == "https://pixelscan.net/fingerprint-check"


# ---------------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------------


def test_run_happy_path_reports_site_verbatim():
    launcher = FakeLauncher(signals=PIXELSCAN_SIGNALS)
    result = make_service(launcher).run("p1")

    assert result["profile"] == "p1"
    assert result["site"] == "pixelscan"
    assert result["site_url"] == "https://pixelscan.net/fingerprint-check"
    assert result["status"] == "ok"
    assert result["loaded"] is True
    assert result["settled"] is True
    assert result["page_title"] == "PixelScan"
    assert result["raw_text"] == FAKE_PAGE_TEXT
    assert result["raw_text_truncated"] is False
    assert result["signals"]["verdict"]["value"] == "Consistent"
    assert result["signals"]["verdict"]["source"] == "[class*='verdict']"
    # Wave-4 fix A: PixelScan shows no numeric score, so the catalogue has
    # no "score" signal for it any more (the old assertion for it was
    # removed with the signal, not weakened — there is nothing to read).
    assert "score" not in result["signals"]
    assert result["screenshot_png_base64"] == FAKE_PNG
    assert result["screenshot_error"] is None
    assert result["warnings"] == []
    # Only the four allowed control actions were used.
    actions = {call[1] for call in launcher.calls}
    assert actions <= {"navigate", "text", "evaluate", "screenshot"}
    navigate = [c for c in launcher.calls if c[1] == "navigate"][0]
    assert navigate[2]["url"] == "https://pixelscan.net/fingerprint-check"


def test_run_iphey_uses_iphey_url_and_signals():
    launcher = FakeLauncher(signals=IPHEY_SIGNALS, nav_title="IPHey")
    result = make_service(launcher).run("p1", site="iphey")

    assert result["site"] == "iphey"
    assert result["site_url"] == "https://iphey.com"
    assert result["status"] == "ok"
    assert result["signals"]["trust_score"]["value"] == "Trust score: 88"
    assert result["signals"]["verdict"]["value"] == "Passed"
    navigate = [c for c in launcher.calls if c[1] == "navigate"][0]
    assert navigate[2]["url"] == "https://iphey.com"


def test_custom_site_is_configurable():
    sites = dict(LEAK_TEST_SITES)
    sites["example"] = LeakTestSite(
        key="example",
        name="Example",
        url="https://example.test",
        signals=(SignalSpec("verdict", "Verdict", ("h1",)),),
    )
    launcher = FakeLauncher(signals={"verdict": {"selector": "h1", "text": "Example verdict"}})
    result = make_service(launcher, sites=sites).run("p1", site="example")
    assert result["site"] == "example"
    assert result["signals"]["verdict"]["value"] == "Example verdict"


def test_settle_skipped_with_zero_timeout():
    launcher = FakeLauncher(signals=PIXELSCAN_SIGNALS)
    result = make_service(launcher).run("p1", settle_timeout_s=0)
    assert result["settled"] is True
    assert result["settle_note"] is not None
    assert "skipped" in result["settle_note"]


# ---------------------------------------------------------------------------
# Errors: unknown site, not running, timeouts
# ---------------------------------------------------------------------------


def test_unknown_site_raises_value_error():
    launcher = FakeLauncher()
    with pytest.raises(ValueError, match="Unknown leak-test site 'nope'"):
        make_service(launcher).run("p1", site="nope")
    assert launcher.calls == []


def test_not_running_raises_409_and_makes_no_calls():
    launcher = FakeLauncher(running=False)
    with pytest.raises(LeakTestError) as excinfo:
        make_service(launcher).run("p1")
    assert excinfo.value.status == 409
    assert "not running" in str(excinfo.value)
    assert launcher.calls == []


def test_control_409_propagates_when_browser_dies_mid_run():
    launcher = FakeLauncher(nav_error=BrowserControlError("Browser is not running", status=409))
    with pytest.raises(LeakTestError) as excinfo:
        make_service(launcher).run("p1")
    assert excinfo.value.status == 409


def test_navigate_playwright_timeout_maps_to_504():
    launcher = FakeLauncher(nav_error=BrowserControlError("Timeout 30000ms exceeded", status=422))
    with pytest.raises(LeakTestError) as excinfo:
        make_service(launcher).run("p1")
    assert excinfo.value.status == 504
    assert "Timed out" in str(excinfo.value)


def test_load_timeout_when_page_never_reports_complete():
    launcher = FakeLauncher(ready_states=itertools.cycle(["loading"]))
    with pytest.raises(LeakTestError) as excinfo:
        make_service(launcher).run("p1", load_timeout_s=0.05)
    assert excinfo.value.status == 504
    assert "finish loading" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Unreadable handling: layout changed, captures failing
# ---------------------------------------------------------------------------


def test_signals_unreadable_when_no_selector_matches():
    """Site layout changed: nothing is guessed, raw text still returned."""
    launcher = FakeLauncher(signals={"verdict": None, "score": None})
    result = make_service(launcher).run("p1")

    assert result["status"] == "partial"
    assert result["raw_text"] == FAKE_PAGE_TEXT
    assert result["screenshot_png_base64"] == FAKE_PNG
    # Wave-4 fix A: pixelscan has only the verdict signal now (no score —
    # the site shows no numeric score); the old loop over ("verdict",
    # "score") encoded the removed signal.
    for key in ("verdict",):
        signal = result["signals"][key]
        assert signal["value"] == "unreadable"
        assert signal["source"] is None
        assert "layout may have changed" in signal["reason"]
    assert any("Could not read from the site" in w for w in result["warnings"])


def test_signals_unreadable_when_extraction_fails():
    launcher = FakeLauncher(signals_error=BrowserControlError("Evaluation failed", status=422))
    result = make_service(launcher).run("p1")
    assert result["status"] == "partial"
    assert result["signals"]["verdict"]["value"] == "unreadable"
    assert "extraction failed" in result["signals"]["verdict"]["reason"].lower()


def test_settle_timeout_returns_partial_with_note_not_an_error():
    """Page text keeps changing: report honestly, still return the text."""
    launcher = FakeLauncher(
        signals=PIXELSCAN_SIGNALS,
        body_lengths=itertools.cycle([10, 20, 30]),
    )
    result = make_service(launcher).run("p1", settle_timeout_s=0.05)

    assert result["status"] == "partial"
    assert result["settled"] is False
    assert result["settle_note"] is not None
    assert "still changing" in result["settle_note"]
    assert result["raw_text"] == FAKE_PAGE_TEXT
    assert result["screenshot_png_base64"] == FAKE_PNG


def test_screenshot_failure_is_partial_not_fatal():
    launcher = FakeLauncher(
        signals=PIXELSCAN_SIGNALS,
        screenshot_error=BrowserControlError("Target closed", status=422),
    )
    result = make_service(launcher).run("p1")
    assert result["status"] == "partial"
    assert result["screenshot_png_base64"] is None
    assert result["screenshot_error"] is not None
    assert result["raw_text"] == FAKE_PAGE_TEXT
    assert result["signals"]["verdict"]["value"] == "Consistent"


def test_text_failure_keeps_result_partial():
    launcher = FakeLauncher(
        signals=PIXELSCAN_SIGNALS,
        text_error=BrowserControlError("No body element", status=422),
    )
    result = make_service(launcher).run("p1")
    assert result["status"] == "partial"
    assert result["raw_text"] == ""
    assert result["signals"]["verdict"]["value"] == "Consistent"
    assert any("page text" in w for w in result["warnings"])


def test_screenshot_can_be_skipped():
    launcher = FakeLauncher(signals=PIXELSCAN_SIGNALS)
    result = make_service(launcher).run("p1", include_screenshot=False)
    assert result["screenshot_png_base64"] is None
    assert result["screenshot_error"] is None
    assert "screenshot" not in {call[1] for call in launcher.calls}


# ---------------------------------------------------------------------------
# API route (TestClient, fakes only — router is mounted in src/api/app.py)
# ---------------------------------------------------------------------------


def make_client(launcher, profiles=("p1",)):
    app = FastAPI()
    app.include_router(leaktest_router)
    pm = SimpleNamespace(profiles={name: object() for name in profiles})
    app.dependency_overrides[get_profile_manager] = lambda: pm
    app.dependency_overrides[get_browser_launcher] = lambda: launcher
    return TestClient(app, raise_server_exceptions=False)


def test_route_run_ok():
    client = make_client(FakeLauncher(signals=PIXELSCAN_SIGNALS))
    resp = client.post("/browser/p1/leaktest", json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["site"] == "pixelscan"
    assert body["status"] == "ok"
    assert body["signals"]["verdict"]["value"] == "Consistent"
    assert body["raw_text"] == FAKE_PAGE_TEXT
    assert body["screenshot_png_base64"] == FAKE_PNG


def test_route_run_with_site_and_options():
    client = make_client(FakeLauncher(signals=IPHEY_SIGNALS, nav_title="IPHey"))
    resp = client.post(
        "/browser/p1/leaktest",
        json={"site": "iphey", "include_screenshot": False},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["site"] == "iphey"
    assert resp.json()["screenshot_png_base64"] is None


def test_route_unknown_profile_404():
    client = make_client(FakeLauncher())
    resp = client.post("/browser/nope/leaktest", json={})
    assert resp.status_code == 404


def test_route_not_running_409():
    client = make_client(FakeLauncher(running=False))
    resp = client.post("/browser/p1/leaktest", json={})
    assert resp.status_code == 409
    assert "not running" in resp.json()["detail"]


def test_route_unknown_site_400():
    client = make_client(FakeLauncher())
    resp = client.post("/browser/p1/leaktest", json={"site": "nope"})
    assert resp.status_code == 400
    assert "Unknown leak-test site" in resp.json()["detail"]


def test_route_sites_lists_both():
    client = make_client(FakeLauncher())
    resp = client.get("/browser/p1/leaktest/sites")
    assert resp.status_code == 200, resp.text
    assert [s["key"] for s in resp.json()["sites"]] == ["pixelscan", "iphey"]
