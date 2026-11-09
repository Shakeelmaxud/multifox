"""Warm-up / cookie robot: human-like browsing, randomised and stoppable.

All tests use a fake launcher (no real browser) and a fake clock (no real
waiting): the fake sleep advances the fake clock, so a whole run with
multi-second dwells completes in milliseconds of real time.
"""

import threading
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.dependencies import get_profile_manager, get_warmup_service
from src.api.routes.warmup import router as warmup_router
from src.models.profile import Profile
from src.services.browser.launcher import BrowserControlError
from src.services.browser.warmup import (
    DEFAULT_SITES,
    WarmupAlreadyRunningError,
    WarmupConfig,
    WarmupService,
)

SITES = ["https://a.test", "https://b.test", "https://c.test", "https://d.test"]


class FakeLauncher:
    """Stands in for BrowserLauncher: records control calls, never a browser."""

    def __init__(self, running=False, fail_sites=None, gone=False, launch_ok=True):
        self.running = running
        self.fail_sites = fail_sites or {}
        self.gone = gone
        self.launch_ok = launch_ok
        self.started: list[str] = []
        self.stopped: list[str] = []
        self.controls: list[tuple[str, dict]] = []

    def is_running(self, name):
        return self.running

    def start_thread(self, profile, log_callback, on_start=None, on_ready=None, on_stop=None):
        self.started.append(profile.name)
        self.running = True
        return True

    def wait_for_launch(self, name, timeout):
        return (self.launch_ok, None if self.launch_ok else "kaboom")

    def stop_profile(self, name, timeout=2):
        self.stopped.append(name)
        self.running = False
        return True

    def control(self, name, action, params=None, timeout=60):
        params = params or {}
        self.controls.append((action, dict(params)))
        if self.gone:
            raise BrowserControlError("Browser is not running", status=409)
        if action == "navigate":
            url = params.get("url", "")
            if url in self.fail_sites:
                raise BrowserControlError(self.fail_sites[url], status=422)
            return {"url": url, "title": "T"}
        if action == "evaluate":
            if "location.href" in params.get("script", ""):
                return {"result": "https://a.test/linked"}
            return {"result": None}
        return {}

    def navigations(self):
        return [p["url"] for a, p in self.controls if a == "navigate"]

    def scrolls(self):
        return [p for a, p in self.controls if a == "evaluate" and "scrollBy" in p["script"]]


class FakeClock:
    """Fake time: sleep() advances the clock instead of waiting.

    Set ``block`` and the first sleep waits until ``release`` is set, so a
    test can observe a run mid-flight and then stop it.
    """

    def __init__(self):
        self.now = 0.0
        self.sleeps: list[float] = []
        self.block = threading.Event()
        self.release = threading.Event()

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        if self.block.is_set():
            self.release.wait(timeout=10)
        self.now += seconds


def make_service(launcher=None, clock=None):
    clock = clock or FakeClock()
    return WarmupService(
        launcher or FakeLauncher(running=True), sleep_fn=clock.sleep, time_fn=clock.time
    ), clock


def fast_config(**overrides):
    """Short dwells, no link following: a run finishes in fake-milliseconds."""
    cfg = {
        "sites": SITES,
        "min_dwell_s": 1.0,
        "max_dwell_s": 2.0,
        "min_scrolls": 2,
        "max_scrolls": 3,
        "scroll_pause_min_s": 1.0,
        "scroll_pause_max_s": 1.5,
        "follow_link_chance": 0.0,
        "mouse_move_chance": 0.0,
    }
    cfg.update(overrides)
    return WarmupConfig(**cfg)


def wait_until_done(svc, name, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = svc.status(name)
        if status is not None and status["state"] != "running":
            return status
        time.sleep(0.01)
    raise AssertionError(f"warm-up for {name} still running after {timeout}s")


# --- default site list -----------------------------------------------------


def test_default_sites_are_varied_and_https():
    assert len(DEFAULT_SITES) >= 10
    assert len(set(DEFAULT_SITES)) == len(DEFAULT_SITES)
    assert all(s.startswith("https://") for s in DEFAULT_SITES)
    joined = " ".join(DEFAULT_SITES)
    for marker in ("google", "youtube", "wikipedia", "bbc", "reddit", "amazon", "github"):
        assert marker in joined


# --- randomisation ---------------------------------------------------------


def test_site_order_is_randomised_but_reproducible_with_seed():
    svc, _ = make_service()
    svc.start(Profile(name="p"), fast_config(seed=42))
    wait_until_done(svc, "p")
    order_one = svc.status("p")["results"]

    svc2, _ = make_service()
    svc2.start(Profile(name="p"), fast_config(seed=42))
    wait_until_done(svc2, "p")
    order_two = svc2.status("p")["results"]

    assert [r["site"] for r in order_one] == [r["site"] for r in order_two]
    assert [r["site"] for r in order_one] != SITES  # shuffled, not input order
    assert sorted(r["site"] for r in order_one) == sorted(SITES)  # each site once


def test_different_seeds_give_different_orders():
    orders = set()
    for seed in (1, 2, 3, 4, 5):
        svc, _ = make_service()
        svc.start(Profile(name="p"), fast_config(seed=seed))
        wait_until_done(svc, "p")
        orders.add(tuple(r["site"] for r in svc.status("p")["results"]))
    assert len(orders) > 1


def test_dwell_scrolls_and_pauses_stay_inside_configured_ranges():
    svc, clock = make_service()
    launcher = svc._launcher
    # Dwell 3-4s with 1.0-1.5s pauses guarantees at least 2 scroll iterations.
    svc.start(Profile(name="p"), fast_config(min_dwell_s=3.0, max_dwell_s=4.0))
    status = wait_until_done(svc, "p")

    assert status["state"] == "done"
    assert status["sites_done"] == len(SITES)
    for result in status["results"]:
        assert result["status"] == "loaded"
        assert 3.0 <= result["seconds"] <= 4.0 + 1.5  # dwell + one final pause
        assert 2 <= result["scrolls"] <= 3
    assert all(1.0 <= s <= 1.5 for s in clock.sleeps)
    assert len(launcher.scrolls()) == sum(r["scrolls"] for r in status["results"])


def test_link_following_is_recorded():
    svc, _ = make_service()
    svc.start(Profile(name="p"), fast_config(follow_link_chance=1.0, seed=7))
    status = wait_until_done(svc, "p")
    assert all(r["followed_link"] for r in status["results"])
    assert all(r["followed_url"] == "https://a.test/linked" for r in status["results"])


# --- progress and stop -----------------------------------------------------


def test_progress_is_visible_while_running_then_stop_ends_the_run():
    clock = FakeClock()
    clock.block.set()
    svc, _ = make_service(clock=clock)
    svc.start(Profile(name="p"), fast_config())

    deadline = time.time() + 5
    while time.time() < deadline and not clock.sleeps:
        time.sleep(0.01)
    assert clock.sleeps, "worker never reached its first pause"

    mid = svc.status("p")
    assert mid["state"] == "running"
    assert mid["current_site"] is not None
    assert mid["sites_done"] == 0
    assert mid["sites_total"] == len(SITES)
    assert mid["elapsed_s"] >= 0
    assert mid["results"] == []

    assert svc.stop("p")["state"] == "running"  # stop is noticed at the next pause
    clock.release.set()
    status = wait_until_done(svc, "p")

    assert status["state"] == "stopped"
    assert status["sites_done"] < len(SITES)
    assert status["results"][-1]["status"] == "stopped"
    assert svc._launcher.navigations() == [status["results"][0]["site"]]


def test_second_start_while_running_raises_and_restart_after_stop_works():
    clock = FakeClock()
    clock.block.set()
    svc, _ = make_service(clock=clock)
    svc.start(Profile(name="p"), fast_config())
    with pytest.raises(WarmupAlreadyRunningError):
        svc.start(Profile(name="p"), fast_config())
    svc.stop("p")
    clock.release.set()
    wait_until_done(svc, "p")
    # A finished run frees the profile for a new one.
    clock.block.clear()
    clock.release.clear()
    svc.start(Profile(name="p"), fast_config(seed=3))
    assert wait_until_done(svc, "p")["state"] == "done"


def test_stop_with_no_run_returns_none():
    svc, _ = make_service()
    assert svc.stop("nobody") is None
    assert svc.status("nobody") is None


# --- failure handling ------------------------------------------------------


def test_failed_site_is_recorded_and_the_run_continues():
    launcher = FakeLauncher(running=True, fail_sites={"https://b.test": "net::ERR_FAILED"})
    svc, _ = make_service(launcher=launcher)
    svc.start(Profile(name="p"), fast_config())
    status = wait_until_done(svc, "p")

    assert status["state"] == "done"
    assert status["sites_done"] == len(SITES)
    failed = [r for r in status["results"] if r["site"] == "https://b.test"]
    assert len(failed) == 1
    assert failed[0]["status"] == "failed"
    assert "ERR_FAILED" in (failed[0]["error"] or "")
    assert all(r["status"] == "loaded" for r in status["results"] if r["site"] != "https://b.test")


def test_browser_dying_mid_run_aborts_with_failed_state():
    launcher = FakeLauncher(running=True, gone=True)
    svc, _ = make_service(launcher=launcher)
    svc.start(Profile(name="p"), fast_config())
    status = wait_until_done(svc, "p")

    assert status["state"] == "failed"
    assert "Browser stopped responding" in (status["error"] or "")
    assert len(launcher.navigations()) == 1  # no point trying the rest


def test_launch_failure_fails_the_run_without_visiting_sites():
    launcher = FakeLauncher(running=False, launch_ok=False)
    svc, _ = make_service(launcher=launcher)
    svc.start(Profile(name="p"), fast_config())
    status = wait_until_done(svc, "p")

    assert status["state"] == "failed"
    assert "kaboom" in (status["error"] or "")
    assert launcher.navigations() == []


def test_config_validation_rejects_bad_ranges():
    svc, _ = make_service()
    bad = [
        WarmupConfig(sites=[]),
        WarmupConfig(min_dwell_s=10, max_dwell_s=5),
        WarmupConfig(min_scrolls=5, max_scrolls=2),
        WarmupConfig(follow_link_chance=1.5),
        WarmupConfig(max_sites=0),
    ]
    for cfg in bad:
        with pytest.raises(ValueError):
            svc.start(Profile(name="p"), cfg)


# --- launch behaviour ------------------------------------------------------


def test_stopped_profile_is_launched_and_running_one_is_reused():
    launcher = FakeLauncher(running=False)
    svc, _ = make_service(launcher=launcher)
    svc.start(Profile(name="p"), fast_config())
    assert wait_until_done(svc, "p")["state"] == "done"
    assert launcher.started == ["p"]
    assert launcher.navigations()

    launcher2 = FakeLauncher(running=True)
    svc2, _ = make_service(launcher=launcher2)
    svc2.start(Profile(name="p"), fast_config())
    assert wait_until_done(svc2, "p")["state"] == "done"
    assert launcher2.started == []


def test_stop_browser_when_done_stops_the_browser():
    launcher = FakeLauncher(running=False)
    svc, _ = make_service(launcher=launcher)
    svc.start(Profile(name="p"), fast_config(stop_browser_when_done=True))
    assert wait_until_done(svc, "p")["state"] == "done"
    assert launcher.stopped == ["p"]


# --- API routes ------------------------------------------------------------


class FakeProfileManager:
    def __init__(self, names):
        self.profiles = {n: Profile(name=n) for n in names}


@pytest.fixture
def api_client():
    clock = FakeClock()
    launcher = FakeLauncher(running=True)
    svc, _ = make_service(launcher=launcher, clock=clock)
    app = FastAPI()
    app.include_router(warmup_router)
    app.dependency_overrides[get_profile_manager] = lambda: FakeProfileManager(["p"])
    app.dependency_overrides[get_warmup_service] = lambda: svc
    with TestClient(app) as client:
        yield client, svc, clock


def test_api_start_and_status_flow(api_client):
    client, svc, _ = api_client
    resp = client.post(
        "/browser/p/warmup/start",
        json={"sites": SITES, "seed": 1, "min_dwell_s": 1, "max_dwell_s": 1},
    )
    assert resp.status_code == 202
    assert resp.json()["profile"] == "p"
    assert resp.json()["sites_total"] == len(SITES)

    status = wait_until_done(svc, "p")
    assert status["state"] == "done"
    got = client.get("/browser/p/warmup/status")
    assert got.status_code == 200
    assert got.json()["state"] == "done"
    assert got.json()["sites_done"] == len(SITES)
    assert all(r["status"] == "loaded" for r in got.json()["results"])


def test_api_unknown_profile_is_404(api_client):
    client, _, _ = api_client
    assert client.post("/browser/nope/warmup/start", json={}).status_code == 404
    assert client.get("/browser/nope/warmup/status").status_code == 404
    assert client.post("/browser/nope/warmup/stop").status_code == 404


def test_api_no_run_yet_is_404(api_client):
    client, _, _ = api_client
    assert client.get("/browser/p/warmup/status").status_code == 404
    assert client.post("/browser/p/warmup/stop").status_code == 404


def test_api_second_start_while_running_is_409(api_client):
    client, svc, clock = api_client
    clock.block.set()
    assert client.post("/browser/p/warmup/start", json={"sites": SITES}).status_code == 202
    assert client.post("/browser/p/warmup/start", json={"sites": SITES}).status_code == 409
    assert client.post("/browser/p/warmup/stop").status_code == 200
    clock.release.set()
    assert wait_until_done(svc, "p")["state"] == "stopped"


def test_api_bad_ranges_are_422(api_client):
    client, _, _ = api_client
    resp = client.post("/browser/p/warmup/start", json={"min_dwell_s": 10, "max_dwell_s": 5})
    assert resp.status_code == 422
