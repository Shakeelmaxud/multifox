"""Warm-up / cookie robot: human-like automated browsing for a profile.

A warm-up run launches the profile's browser when it is stopped (or reuses
the running one), then visits a varied list of popular sites, spending a
realistic amount of time on each: scrolling in small irregular increments,
pausing for irregular lengths, occasionally following an in-page link, then
moving on. The point is cookie/history warm-up that looks like a person
browsing, not a bot: every timing, scroll distance, pause, site order and
session length is randomised, and nothing runs at machine-gun speed.

Runs execute on a background daemon thread so the API never blocks; progress
(current site, sites done, elapsed) and a per-site outcome are kept in a
thread-safe status store that the API routes read. A run can be stopped at
any time through :meth:`WarmupService.stop`.

Only the existing launch + control channel is used (``navigate``,
``evaluate`` for scrolling / link following, and the real ``mouse_move``
action for pointer movement); this module never touches the browser
process directly.
"""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ...core.config import LAUNCH_WAIT_TIMEOUT
from ...core.logging import get_logger
from ...models.profile import Profile
from .launcher import BrowserControlError

logger = get_logger("browser.warmup")

# A varied mix across categories (search, video, encyclopedia, news, social,
# shopping, developer, weather) so the resulting history/cookies look like a
# person with broad interests rather than a single-purpose bot.
DEFAULT_SITES: tuple[str, ...] = (
    "https://www.google.com",
    "https://www.youtube.com",
    "https://www.wikipedia.org",
    "https://www.bbc.com",
    "https://www.reddit.com",
    "https://www.amazon.com",
    "https://www.github.com",
    "https://www.bing.com",
    "https://www.cnn.com",
    "https://www.ebay.com",
    "https://stackoverflow.com",
    "https://www.weather.com",
)

# Control-channel failures that mean the browser itself is gone (not just a
# bad page): there is no point visiting the remaining sites.
_BROWSER_GONE_STATUSES = (409, 503, 504)

# Pick a random same-origin link and follow it. Cross-origin links are
# excluded so a run never wanders onto an unrelated site.
_FOLLOW_LINK_JS = """(() => {
  const links = [...document.querySelectorAll('a[href]')].filter(a => {
    try {
      return a.href.startsWith('http')
        && new URL(a.href).origin === location.origin;
    } catch (e) { return false; }
  });
  if (!links.length) return null;
  const link = links[Math.floor(Math.random() * links.length)];
  const href = link.href;
  location.href = href;
  return href;
})()"""


class WarmupAlreadyRunningError(Exception):
    """A warm-up run is already active for this profile."""


class _BrowserGoneError(Exception):
    """The profile's browser died mid-run; the remaining sites are skipped."""


@dataclass
class WarmupConfig:
    """Per-run knobs. All timings are ranges: each site draws its own values."""

    sites: list[str] | None = None  # None = DEFAULT_SITES
    max_sites: int | None = None  # cap on sites visited this run
    min_dwell_s: float = 8.0  # shortest stay on one site
    max_dwell_s: float = 45.0  # longest stay on one site
    min_scrolls: int = 2
    max_scrolls: int = 8
    scroll_pause_min_s: float = 1.0
    scroll_pause_max_s: float = 4.0
    follow_link_chance: float = 0.35  # per site, 0..1
    follow_link_dwell_min_s: float = 3.0
    follow_link_dwell_max_s: float = 10.0
    mouse_move_chance: float = 0.5  # per scroll step, 0..1
    seed: int | None = None  # fixed seed = reproducible run (tests, debugging)
    stop_browser_when_done: bool = False

    def validate(self) -> None:
        sites = self.sites if self.sites is not None else list(DEFAULT_SITES)
        if not sites:
            raise ValueError("Warm-up needs at least one site")
        if self.max_sites is not None and self.max_sites < 1:
            raise ValueError("max_sites must be at least 1")
        if self.min_dwell_s < 1 or self.max_dwell_s < self.min_dwell_s:
            raise ValueError("Require 1 <= min_dwell_s <= max_dwell_s")
        if self.min_scrolls < 0 or self.max_scrolls < self.min_scrolls:
            raise ValueError("Require 0 <= min_scrolls <= max_scrolls")
        if self.scroll_pause_min_s < 0 or self.scroll_pause_max_s < self.scroll_pause_min_s:
            raise ValueError("Require 0 <= scroll_pause_min_s <= scroll_pause_max_s")
        if not 0.0 <= self.follow_link_chance <= 1.0:
            raise ValueError("follow_link_chance must be between 0 and 1")
        if not 0.0 <= self.mouse_move_chance <= 1.0:
            raise ValueError("mouse_move_chance must be between 0 and 1")
        if self.follow_link_dwell_min_s < 0 or (
            self.follow_link_dwell_max_s < self.follow_link_dwell_min_s
        ):
            raise ValueError("Require 0 <= follow_link_dwell_min_s <= follow_link_dwell_max_s")


@dataclass
class SiteResult:
    """Outcome of one site visit. ``status`` is loaded / failed / stopped."""

    site: str
    status: str = "loaded"
    seconds: float = 0.0
    scrolls: int = 0
    followed_link: bool = False
    followed_url: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "site": self.site,
            "status": self.status,
            "seconds": round(self.seconds, 1),
            "scrolls": self.scrolls,
            "followed_link": self.followed_link,
            "followed_url": self.followed_url,
            "error": self.error,
        }


class _RunState:
    """Mutable state of one run, guarded by its own lock."""

    def __init__(self, profile_name: str, time_fn: Callable[[], float]) -> None:
        self.profile_name = profile_name
        self.state = "running"  # running | done | stopped | failed
        self.started_at = time.time()
        self.started_monotonic = time_fn()
        self.finished_at: float | None = None
        self.current_site: str | None = None
        self.sites_done = 0
        self.sites_total = 0
        self.results: list[SiteResult] = []
        self.error: str | None = None
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def snapshot(self, now_monotonic: float) -> dict[str, Any]:
        with self._lock:
            return {
                "profile": self.profile_name,
                "state": self.state,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "elapsed_s": round(now_monotonic - self.started_monotonic, 1),
                "current_site": self.current_site,
                "sites_done": self.sites_done,
                "sites_total": self.sites_total,
                "results": [r.to_dict() for r in self.results],
                "error": self.error,
            }


class WarmupService:
    """Runs and tracks warm-up sessions, one at a time per profile.

    ``sleep_fn`` / ``time_fn`` are injectable so tests can drive a fake clock
    instead of waiting out real dwell times; production uses time.sleep /
    time.monotonic.
    """

    def __init__(
        self,
        launcher: Any,
        *,
        sleep_fn: Callable[[float], None] | None = None,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        self._launcher = launcher
        self._sleep = sleep_fn or time.sleep
        self._now = time_fn or time.monotonic
        self._lock = threading.Lock()
        self._runs: dict[str, _RunState] = {}

    # --- public API -------------------------------------------------------

    def start(self, profile: Profile, config: WarmupConfig | None = None) -> dict[str, Any]:
        """Start a warm-up run for a profile in the background.

        Launches the profile's browser first when it is stopped. Raises
        WarmupAlreadyRunningError when a run is already active for the
        profile, ValueError on a bad config.
        """
        cfg = config or WarmupConfig()
        cfg.validate()
        with self._lock:
            existing = self._runs.get(profile.name)
            if existing is not None and existing.state == "running":
                raise WarmupAlreadyRunningError(
                    f"Warm-up already running for profile '{profile.name}'"
                )
            state = _RunState(profile.name, self._now)
            self._runs[profile.name] = state
        rng = random.Random(cfg.seed)
        thread = threading.Thread(
            target=self._run,
            args=(profile, cfg, rng, state),
            daemon=True,
            name=f"warmup-{profile.name}",
        )
        state.thread = thread
        thread.start()
        logger.info("Warm-up started for profile: %s", profile.name)
        return state.snapshot(self._now())

    def stop(self, profile_name: str) -> dict[str, Any] | None:
        """Ask a running warm-up to stop; the worker notices at the next pause.

        Returns the latest status snapshot, or None when the profile never had
        a run. A finished run is returned unchanged (stopping it is a no-op).
        """
        with self._lock:
            state = self._runs.get(profile_name)
        if state is None:
            return None
        state.stop.set()
        return state.snapshot(self._now())

    def status(self, profile_name: str) -> dict[str, Any] | None:
        """Latest status snapshot for a profile, or None when it never ran."""
        with self._lock:
            state = self._runs.get(profile_name)
        if state is None:
            return None
        return state.snapshot(self._now())

    def statuses(self) -> dict[str, dict[str, Any]]:
        """Status snapshots for every profile that has ever run a warm-up."""
        with self._lock:
            states = list(self._runs.values())
        now = self._now()
        return {s.profile_name: s.snapshot(now) for s in states}

    # --- worker -----------------------------------------------------------

    def _run(
        self,
        profile: Profile,
        config: WarmupConfig,
        rng: random.Random,
        state: _RunState,
    ) -> None:
        name = profile.name
        try:
            if not self._ensure_browser(profile, state):
                return
            sites = self._pick_sites(config, rng)
            with state._lock:
                state.sites_total = len(sites)
            for site in sites:
                if state.stop.is_set():
                    break
                with state._lock:
                    state.current_site = site
                result = self._visit_site(name, site, config, rng, state)
                with state._lock:
                    state.results.append(result)
                    state.sites_done += 1
                    state.current_site = None
                if state.stop.is_set():
                    break
            with state._lock:
                state.state = "stopped" if state.stop.is_set() else "done"
        except _BrowserGoneError as e:
            self._fail(state, str(e))
        except Exception as e:  # never let the worker thread die silently
            logger.exception("Warm-up failed for profile %s: %s", name, e)
            self._fail(state, f"{type(e).__name__}: {e}")
        finally:
            with state._lock:
                state.finished_at = time.time()
                state.current_site = None
            logger.info(
                "Warm-up %s for profile %s: %d/%d sites",
                state.state,
                name,
                state.sites_done,
                state.sites_total,
            )
            if config.stop_browser_when_done and state.state in ("done", "stopped"):
                try:
                    self._launcher.stop_profile(name)
                except Exception as e:  # best-effort cleanup, never fail the run
                    logger.warning("Warm-up could not stop browser for %s: %s", name, e)

    def _fail(self, state: _RunState, error: str) -> None:
        with state._lock:
            state.state = "failed"
            state.error = error

    def _ensure_browser(self, profile: Profile, state: _RunState) -> bool:
        """Launch the profile when stopped; True when a browser is usable."""
        name = profile.name
        if self._launcher.is_running(name):
            return True
        started = self._launcher.start_thread(profile, lambda m: logger.info("[warmup] %s", m))
        if not started:
            # Lost a race with another launch; re-check before giving up.
            if self._launcher.is_running(name):
                return True
            self._fail(state, "Browser could not be started")
            return False
        ok, error = self._launcher.wait_for_launch(name, LAUNCH_WAIT_TIMEOUT)
        if not ok:
            self._fail(state, f"Launch failed: {error}")
            return False
        return True

    def _pick_sites(self, config: WarmupConfig, rng: random.Random) -> list[str]:
        sites = list(dict.fromkeys(config.sites if config.sites is not None else DEFAULT_SITES))
        rng.shuffle(sites)
        if config.max_sites is not None:
            sites = sites[: config.max_sites]
        return sites

    # --- one site ---------------------------------------------------------

    def _visit_site(
        self,
        name: str,
        site: str,
        config: WarmupConfig,
        rng: random.Random,
        state: _RunState,
    ) -> SiteResult:
        attempt_started = self._now()
        result = SiteResult(site=site)
        try:
            self._launcher.control(name, "navigate", {"url": site, "wait_until": "load"})
        except BrowserControlError as e:
            if e.status in _BROWSER_GONE_STATUSES:
                raise _BrowserGoneError(f"Browser stopped responding: {e}") from e
            result.status = "failed"
            result.error = str(e)
            result.seconds = self._now() - attempt_started
            return result

        # The dwell clock starts AFTER navigation returns: a slow load used
        # to eat the whole dwell (live: 16s loads with 0 scrolls on a 6s
        # max dwell). Load time is not dwell time.
        started = self._now()
        dwell = rng.uniform(config.min_dwell_s, config.max_dwell_s)
        planned_scrolls = rng.randint(config.min_scrolls, config.max_scrolls)
        scrolls = 0
        while self._now() - started < dwell and not state.stop.is_set():
            if scrolls < planned_scrolls:
                self._scroll(name, rng)
                scrolls += 1
            if rng.random() < config.mouse_move_chance:
                self._mouse_move(name, rng)
            self._sleep(rng.uniform(config.scroll_pause_min_s, config.scroll_pause_max_s))
        # min_scrolls is a real floor where feasible: if the dwell ran out
        # before the planned minimum executed (long pauses, short dwell),
        # run the missing scrolls now that the page is loaded. No extra
        # sleeps here — the floor scrolls are catch-up, not extra dwell.
        # (A true floor is not achievable when the browser is gone or the
        # run is stopped mid-site; those paths raise / break out above.)
        while scrolls < config.min_scrolls and not state.stop.is_set():
            self._scroll(name, rng)
            scrolls += 1
        result.scrolls = scrolls

        if not state.stop.is_set() and rng.random() < config.follow_link_chance:
            followed = self._follow_random_link(name, rng)
            if followed:
                result.followed_link = True
                result.followed_url = followed
                extra = rng.uniform(config.follow_link_dwell_min_s, config.follow_link_dwell_max_s)
                # Cap the follow-up so per-site totals stay within the
                # configured maxima: the followed link used to add its full
                # 3–10s dwell plus a scroll per pause on top of the main
                # dwell (live: 55.8s vs a 45s max dwell, 12 vs 8 scrolls).
                remaining = config.max_dwell_s - (self._now() - started)
                extra = min(extra, max(0.0, remaining))
                extra_started = self._now()
                while (
                    self._now() - extra_started < extra
                    and not state.stop.is_set()
                    and result.scrolls < config.max_scrolls
                ):
                    self._scroll(name, rng)
                    result.scrolls += 1
                    self._sleep(rng.uniform(config.scroll_pause_min_s, config.scroll_pause_max_s))

        result.seconds = self._now() - started
        if state.stop.is_set():
            result.status = "stopped"
            result.error = "Warm-up stopped by user"
        return result

    def _scroll(self, name: str, rng: random.Random) -> None:
        """One irregular scroll: mostly down, sometimes back up a little."""
        delta = rng.randint(200, 900) if rng.random() < 0.8 else -rng.randint(100, 400)
        try:
            self._launcher.control(name, "evaluate", {"script": f"window.scrollBy(0, {delta})"})
        except BrowserControlError as e:
            if e.status in _BROWSER_GONE_STATUSES:
                raise _BrowserGoneError(f"Browser stopped responding: {e}") from e
            logger.debug("Warm-up scroll failed for %s: %s", name, e)

    def _mouse_move(self, name: str, rng: random.Random) -> None:
        """Real pointer movement via the control channel's ``mouse_move``
        action (Playwright ``page.mouse.move``) — not a synthetic
        MouseEvent, which most pages cannot tell from a real move and some
        ignore entirely. Same random positions as before."""
        x = rng.randint(100, 1200)
        y = rng.randint(100, 700)
        try:
            self._launcher.control(name, "mouse_move", {"x": x, "y": y, "steps": rng.randint(2, 6)})
        except BrowserControlError as e:
            if e.status in _BROWSER_GONE_STATUSES:
                raise _BrowserGoneError(f"Browser stopped responding: {e}") from e
            logger.debug("Warm-up mouse move failed for %s: %s", name, e)

    def _follow_random_link(self, name: str, rng: random.Random) -> str | None:
        """Follow one random same-origin link; None when there is none."""
        try:
            outcome = self._launcher.control(name, "evaluate", {"script": _FOLLOW_LINK_JS})
        except BrowserControlError as e:
            if e.status in _BROWSER_GONE_STATUSES:
                raise _BrowserGoneError(f"Browser stopped responding: {e}") from e
            logger.debug("Warm-up link follow failed for %s: %s", name, e)
            return None
        href = (outcome or {}).get("result") if isinstance(outcome, dict) else None
        return href if isinstance(href, str) and href else None


__all__ = [
    "DEFAULT_SITES",
    "SiteResult",
    "WarmupAlreadyRunningError",
    "WarmupConfig",
    "WarmupService",
]
