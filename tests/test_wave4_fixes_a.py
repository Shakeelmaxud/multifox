"""Wave-4 Fix Pass A regressions: leak-test, warm-up, RPA, update script.

Each test pins one fix from the Wave-4 report so the old behaviour cannot
come back silently. Fakes only — no real browser, no network.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import pathlib
import subprocess
import sys
import threading
import time

import pytest
from pydantic import ValidationError

from src.api.routes import leaktest as leaktest_route
from src.api.routes import rpa as rpa_route
from src.api.schemas.warmup import WarmupStartRequest
from src.models.profile import Profile
from src.services.automation.runner import TemplateRunner
from src.services.browser.leaktest import (
    LEAK_TEST_SITES,
    LeakTestService,
)
from src.services.browser.warmup import WarmupConfig, WarmupService

FAKE_PAGE_TEXT = "PixelScan\nYour browser fingerprint looks consistent."
FAKE_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


# ---------------------------------------------------------------------------
# Fix 1 + 2: leak-test catalogue, placeholders, busy settle
# ---------------------------------------------------------------------------


def test_pixelscan_uses_fingerprint_check_and_has_no_score_signal():
    """Wave-4 #1: the landing page runs no scan; PixelScan shows no number."""
    site = LEAK_TEST_SITES["pixelscan"]
    assert site.url == "https://pixelscan.net/fingerprint-check"
    assert [s.key for s in site.signals] == ["verdict"]
    verdict = site.signals[0]
    assert verdict.selectors[0] == "[class*='status-text']"
    assert verdict.selectors[1] == "[class*='status-error']"


def test_iphey_verdict_targets_hero_status_and_score_rejects_placeholders():
    """Wave-4 #2: verdict slot is #hero-status; placeholder tiles are not scores."""
    site = LEAK_TEST_SITES["iphey"]
    verdict = next(s for s in site.signals if s.key == "verdict")
    assert verdict.selectors[0] == "#hero-status"
    assert verdict.selectors[1] == "[class*='hero-status']"
    score = next(s for s in site.signals if s.key == "trust_score")
    assert "temporary value" in [r.lower() for r in score.reject_substrings]
    assert site.busy_js is not None
    assert "analyzing" in site.busy_js.lower()


class BusyFakeLauncher:
    """Leak-test fake that answers the site busy probe (IPHey)."""

    def __init__(self, *, signals, busy_answers, body_lengths=(120, 120)):
        self._signals = signals
        self._busy = iter(busy_answers)
        self._lengths = iter(body_lengths)
        self.busy_probes = 0

    def is_running(self, name):
        return True

    def control(self, name, action, params=None, timeout=60):
        params = params or {}
        if action == "navigate":
            return {"url": params["url"], "title": "IPHey"}
        if action == "evaluate":
            script = params.get("script", "")
            if "readyState" in script:
                return {"result": "complete"}
            if "aria-label" in script:
                # The busy probe (checks the hero status aria-label); the
                # signals script also embeds "#hero-status" as a selector
                # string, so match on aria-label, not the selector.
                self.busy_probes += 1
                return {"result": next(self._busy, False)}
            if "innerText.length" in script:
                return {"result": next(self._lengths, 120)}
            return {"result": self._signals}
        if action == "text":
            return {"text": FAKE_PAGE_TEXT, "truncated": False}
        if action == "screenshot":
            return {"url": "https://iphey.com", "title": "IPHey", "png_base64": FAKE_PNG}
        raise AssertionError(f"unexpected action {action!r}")


def _iphey_service(launcher, **kwargs):
    kwargs.setdefault("sleep", lambda s: None)
    kwargs.setdefault("poll_interval_s", 0.01)
    return LeakTestService(launcher, **kwargs)


def test_iphey_not_settled_while_busy_then_settles_when_check_finishes():
    """Wave-4 #2: identical text length must not count as settled while
    IPHey's status is still aria-label='Analyzing'."""
    launcher = BusyFakeLauncher(
        signals={
            "trust_score": {"selector": ".code-block.score-tile", "text": "Trust score: 88"},
            "verdict": {"selector": "#hero-status", "text": "Passed"},
        },
        busy_answers=[True, True, False],
    )
    result = _iphey_service(launcher).run("p1", site="iphey")
    assert launcher.busy_probes >= 1
    assert result["settled"] is True
    assert result["status"] == "ok"
    assert result["signals"]["trust_score"]["value"] == "Trust score: 88"


def test_iphey_never_settles_while_busy_returns_partial():
    launcher = BusyFakeLauncher(
        signals={
            "trust_score": {"selector": ".code-block.score-tile", "text": "Trust score: 88"},
            "verdict": {"selector": "#hero-status", "text": "Passed"},
        },
        busy_answers=itertools.repeat(True),
    )
    result = _iphey_service(launcher).run("p1", site="iphey", settle_timeout_s=0.05)
    assert result["settled"] is False
    assert result["status"] == "partial"


def test_iphey_placeholder_score_is_unreadable_not_zero():
    """Wave-4 #2: a tile still showing 'Temporary value' (0 placeholder)
    must not be reported as a score of 0."""
    launcher = BusyFakeLauncher(
        signals={
            "trust_score": {
                "selector": ".code-block.score-tile",
                "text": "0\nMX SCORE\nTemporary value",
            },
            "verdict": {"selector": "#hero-status", "text": "Passed"},
        },
        busy_answers=[False],
    )
    result = _iphey_service(launcher).run("p1", site="iphey")
    signal = result["signals"]["trust_score"]
    assert signal["value"] == "unreadable"
    assert "placeholder" in (signal["reason"] or "").lower()
    assert result["signals"]["verdict"]["value"] == "Passed"


# ---------------------------------------------------------------------------
# Fix 3: docstrings no longer claim the routers are unmounted
# ---------------------------------------------------------------------------


def test_leaktest_and_rpa_docstrings_no_longer_claim_unmounted():
    if sys.flags.optimize >= 2:
        pytest.skip("docstrings stripped by -OO build; nothing to check")
    for module in (leaktest_route, rpa_route):
        doc = module.__doc__ or ""
        assert "not mounted" not in doc
        assert "not yet mounted" not in doc
        assert "app.py" in doc


# ---------------------------------------------------------------------------
# Fix 4: sign_update.py verify --exe
# ---------------------------------------------------------------------------

EXE_BYTES = b"MZ" + b"\x00" * 1024 + b"fake-installer"
ASSET_URL = "https://example.invalid/releases/download/v2.5.0/MultiFox-2.5.0-setup.exe"


def test_sign_update_verify_exe_flag(tmp_path):
    """Wave-4 #4: verify --exe passes for the signed file and fails when
    the installer is tampered with (signature-only verify would say VALID)."""
    repo = pathlib.Path(__file__).resolve().parents[1]
    key_dir = tmp_path / "update-owner"
    exe = tmp_path / "MultiFox-2.5.0-setup.exe"
    exe.write_bytes(EXE_BYTES)
    manifest_path = tmp_path / "update-manifest.json"
    env = {"PYTHONPATH": str(repo), "PATH": os.environ["PATH"]}

    def run(*args):
        return subprocess.run(
            [sys.executable, str(repo / "scripts" / "sign_update.py"), *args],
            capture_output=True,
            text=True,
            cwd=repo,
            env=env,
        )

    assert run("init", "--key-dir", str(key_dir)).returncode == 0
    sign = run(
        "sign",
        "--exe",
        str(exe),
        "--version",
        "2.5.0",
        "--url",
        ASSET_URL,
        "--key-dir",
        str(key_dir),
        "--out",
        str(manifest_path),
    )
    assert sign.returncode == 0, sign.stdout + sign.stderr
    assert json.loads(manifest_path.read_text())["sha256"] == hashlib.sha256(EXE_BYTES).hexdigest()

    ok = run(
        "verify", "--manifest", str(manifest_path), "--key-dir", str(key_dir), "--exe", str(exe)
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "VALID" in ok.stdout
    assert "matches the manifest" in ok.stdout

    exe.write_bytes(b"MZ" + b"\x00" * 1024 + b"tampered-installer")
    bad = run(
        "verify", "--manifest", str(manifest_path), "--key-dir", str(key_dir), "--exe", str(exe)
    )
    assert bad.returncode == 1
    assert "INVALID" in bad.stdout
    assert "does not match the manifest" in bad.stdout

    missing = run(
        "verify",
        "--manifest",
        str(manifest_path),
        "--key-dir",
        str(key_dir),
        "--exe",
        str(tmp_path / "nope.exe"),
    )
    assert missing.returncode == 1
    assert "INVALID" in missing.stdout

    # Without --exe the old behaviour is unchanged: signature-only VALID.
    plain = run("verify", "--manifest", str(manifest_path), "--key-dir", str(key_dir))
    assert plain.returncode == 0
    assert "VALID" in plain.stdout


# ---------------------------------------------------------------------------
# Fixes 5–8: warm-up (fake clock + fake launcher)
# ---------------------------------------------------------------------------


class WarmFakeClock:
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


class WarmFakeLauncher:
    """Records control calls; navigate can simulate a slow load."""

    def __init__(self, *, running=True, navigate_delay_s=0.0, clock=None):
        self.running = running
        self.navigate_delay_s = navigate_delay_s
        self.clock = clock
        self.controls: list[tuple[str, dict]] = []

    def is_running(self, name):
        return self.running

    def start_thread(self, profile, log_callback, **kwargs):
        self.running = True
        return True

    def wait_for_launch(self, name, timeout):
        return (True, None)

    def stop_profile(self, name, timeout=2):
        self.running = False
        return True

    def control(self, name, action, params=None, timeout=60):
        params = params or {}
        self.controls.append((action, dict(params)))
        if action == "navigate":
            if self.navigate_delay_s and self.clock is not None:
                self.clock.now += self.navigate_delay_s
            return {"url": params.get("url", ""), "title": "T"}
        if action == "evaluate":
            if "location.href" in params.get("script", ""):
                return {"result": "https://a.test/linked"}
            return {"result": None}
        return {}

    def mouse_moves(self):
        return [p for a, p in self.controls if a == "mouse_move"]

    def synthetic_mouse_events(self):
        return [
            p for a, p in self.controls if a == "evaluate" and "MouseEvent" in p.get("script", "")
        ]


def _warm_service(launcher, clock):
    return WarmupService(launcher, sleep_fn=clock.sleep, time_fn=clock.time)


def _wait_done(svc, name, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = svc.status(name)
        if status is not None and status["state"] != "running":
            return status
        time.sleep(0.01)
    raise AssertionError(f"warm-up for {name} still running after {timeout}s")


def test_dwell_clock_starts_after_slow_navigation():
    """Wave-4 #5: a 16s load must not eat a 6s dwell (old: 0 scrolls)."""
    clock = WarmFakeClock()
    launcher = WarmFakeLauncher(navigate_delay_s=16.0, clock=clock)
    svc = _warm_service(launcher, clock)
    svc.start(
        Profile(name="p"),
        WarmupConfig(
            sites=["https://a.test"],
            min_dwell_s=6.0,
            max_dwell_s=6.0,
            min_scrolls=2,
            max_scrolls=2,
            scroll_pause_min_s=0.5,
            scroll_pause_max_s=0.5,
            follow_link_chance=0.0,
            mouse_move_chance=0.0,
        ),
    )
    status = _wait_done(svc, "p")
    result = status["results"][0]
    assert result["status"] == "loaded"
    assert result["scrolls"] == 2
    # Dwell only: 6s + one final pause, not 16s load + 6s.
    assert 6.0 <= result["seconds"] <= 7.0


def test_min_scrolls_is_a_floor_when_dwell_runs_out_first():
    """Wave-4 #5: min_scrolls=3 with a 1s dwell and 1s pauses still scrolls 3x."""
    clock = WarmFakeClock()
    launcher = WarmFakeLauncher()
    svc = _warm_service(launcher, clock)
    svc.start(
        Profile(name="p"),
        WarmupConfig(
            sites=["https://a.test"],
            min_dwell_s=1.0,
            max_dwell_s=1.0,
            min_scrolls=3,
            max_scrolls=3,
            scroll_pause_min_s=1.0,
            scroll_pause_max_s=1.0,
            follow_link_chance=0.0,
            mouse_move_chance=0.0,
        ),
    )
    status = _wait_done(svc, "p")
    assert status["results"][0]["scrolls"] == 3


def test_followed_link_stays_within_configured_maxima():
    """Wave-4 #6: follow-up dwell/scrolls are capped at max_dwell/max_scrolls."""
    clock = WarmFakeClock()
    launcher = WarmFakeLauncher()
    svc = _warm_service(launcher, clock)
    svc.start(
        Profile(name="p"),
        WarmupConfig(
            sites=["https://a.test"],
            min_dwell_s=6.0,
            max_dwell_s=6.0,
            min_scrolls=1,
            max_scrolls=3,
            scroll_pause_min_s=1.0,
            scroll_pause_max_s=1.0,
            follow_link_chance=1.0,
            follow_link_dwell_min_s=3.0,
            follow_link_dwell_max_s=10.0,
            mouse_move_chance=0.0,
            seed=7,
        ),
    )
    status = _wait_done(svc, "p")
    result = status["results"][0]
    assert result["followed_link"] is True
    assert result["scrolls"] <= 3
    assert result["seconds"] <= 6.0 + 1.0 + 0.01  # max dwell + one final pause


def test_mouse_moves_use_real_mouse_move_action():
    """Wave-4 #8: no synthetic MouseEvent dispatch any more."""
    clock = WarmFakeClock()
    launcher = WarmFakeLauncher()
    svc = _warm_service(launcher, clock)
    svc.start(
        Profile(name="p"),
        WarmupConfig(
            sites=["https://a.test"],
            min_dwell_s=2.0,
            max_dwell_s=2.0,
            min_scrolls=1,
            max_scrolls=1,
            scroll_pause_min_s=0.5,
            scroll_pause_max_s=0.5,
            follow_link_chance=0.0,
            mouse_move_chance=1.0,
        ),
    )
    assert _wait_done(svc, "p")["state"] == "done"
    assert launcher.mouse_moves(), "expected real mouse_move control calls"
    for params in launcher.mouse_moves():
        assert 100 <= params["x"] <= 1200
        assert 100 <= params["y"] <= 700
        assert params["steps"] >= 1
    assert launcher.synthetic_mouse_events() == []


def test_warmup_request_schema_carries_tuning_fields():
    """Wave-4 #7: new request fields wire through to WarmupConfig."""
    req = WarmupStartRequest(
        scroll_pause_min_s=2.0,
        scroll_pause_max_s=3.0,
        mouse_move_chance=0.25,
        follow_link_dwell_min_s=4.0,
        follow_link_dwell_max_s=5.0,
    )
    cfg = req.to_config()
    assert cfg.scroll_pause_min_s == 2.0
    assert cfg.scroll_pause_max_s == 3.0
    assert cfg.mouse_move_chance == 0.25
    assert cfg.follow_link_dwell_min_s == 4.0
    assert cfg.follow_link_dwell_max_s == 5.0
    # Defaults match the config defaults.
    default_cfg = WarmupStartRequest().to_config()
    plain = WarmupConfig()
    assert default_cfg.scroll_pause_min_s == plain.scroll_pause_min_s
    assert default_cfg.scroll_pause_max_s == plain.scroll_pause_max_s
    assert default_cfg.mouse_move_chance == plain.mouse_move_chance
    assert default_cfg.follow_link_dwell_min_s == plain.follow_link_dwell_min_s
    assert default_cfg.follow_link_dwell_max_s == plain.follow_link_dwell_max_s
    with pytest.raises(ValidationError):
        WarmupStartRequest(scroll_pause_min_s=5.0, scroll_pause_max_s=1.0)
    with pytest.raises(ValidationError):
        WarmupStartRequest(follow_link_dwell_min_s=9.0, follow_link_dwell_max_s=2.0)


# ---------------------------------------------------------------------------
# Fix 9: RPA navigate retry on interruption
# ---------------------------------------------------------------------------

TINY_PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


class RetryFakeLauncher:
    def __init__(self, *, navigate_error=None, fail_first_navigate=False):
        self.running = True
        self.calls: list[tuple[str, str, dict]] = []
        self._navigate_error = navigate_error
        self._fail_first = fail_first_navigate
        self._failed_once = False

    def is_running(self, profile_name):
        return self.running

    def control(self, profile_name, action, params=None, timeout=60):
        params = params or {}
        self.calls.append((profile_name, action, params))
        if action == "navigate":
            if self._fail_first and not self._failed_once:
                self._failed_once = True
                raise Exception(
                    "Navigation to https://example.com is interrupted by another navigation"
                )
            if self._navigate_error is not None:
                raise self._navigate_error
        if action == "screenshot":
            return {"url": "https://example.com", "png_base64": TINY_PNG_B64}
        return {"url": "https://example.com", "title": "Example"}


def _runner(launcher, tmp_path):
    return TemplateRunner(
        launcher,
        screenshots_dir=tmp_path / "shots",
        runs_dir=tmp_path / "runs",
    )


def test_rpa_navigate_retries_once_when_interrupted(tmp_path):
    """Wave-4 #9: a navigate interrupted by another navigation is retried
    once instead of failing the run."""
    launcher = RetryFakeLauncher(fail_first_navigate=True)
    log = _runner(launcher, tmp_path).run(
        {"name": "t", "steps": [{"type": "navigate", "url": "https://example.com"}]},
        "work",
    )
    assert log["status"] == "completed"
    navigates = [c for c in launcher.calls if c[1] == "navigate"]
    assert len(navigates) == 2


def test_rpa_navigate_does_not_retry_other_errors(tmp_path):
    """Wave-4 #9: only the interruption race is retried; other failures
    still fail the step immediately."""
    launcher = RetryFakeLauncher(navigate_error=Exception("net::ERR_FAILED"))
    log = _runner(launcher, tmp_path).run(
        {"name": "t", "steps": [{"type": "navigate", "url": "https://example.com"}]},
        "work",
    )
    assert log["status"] == "failed"
    navigates = [c for c in launcher.calls if c[1] == "navigate"]
    assert len(navigates) == 1


# ---------------------------------------------------------------------------
# Fix 10: launch-error truncation raised from 220 to 1000 chars
# ---------------------------------------------------------------------------


def test_launch_failed_error_keeps_500_chars():
    """Wave-4 #10: the old 220-char cap hid causes like 'no DISPLAY
    environment variable specified'; the call site now allows 1000."""
    from src.services.browser.runner import _compact_error

    long_msg = "x" * 500
    assert _compact_error(Exception(long_msg), 1000) == long_msg
    assert _compact_error(Exception(long_msg), 220).endswith("...")
    repo = pathlib.Path(__file__).resolve().parents[1]
    source = (repo / "src" / "services" / "browser" / "runner.py").read_text()
    launch_line = next(
        line for line in source.splitlines() if "LAUNCH_FAILED" in line and "_compact_error" in line
    )
    assert "_compact_error(e, 1000)" in launch_line
