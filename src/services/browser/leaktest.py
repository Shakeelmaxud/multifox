"""Fingerprint leak test: drive a RUNNING profile to a leak-test site and
report exactly what the site says about that profile's fingerprint.

Only the control actions already in control.py are used (navigate / text /
evaluate / screenshot) via ``IBrowserLauncher.control``. Nothing here invents
a score, a percentage or a verdict: the structured ``signals`` are verbatim
text read from the site's own result elements, and anything that cannot be
read is returned as ``"unreadable"`` with the reason. The full page text and
a screenshot are always included so the user can see the site's own result.

Caveats, stated plainly rather than hidden:

* PixelScan's selectors were verified against the live site on 2026-11-09:
  the scan runs on ``https://pixelscan.net/fingerprint-check`` (the
  landing page runs no scan), the verdict renders in
  ``[class*='status-text']`` (full line) / ``[class*='status-error']``
  (single word). PixelScan shows NO numeric score anywhere, so the
  catalogue has no ``score`` signal for it — inventing one would be worse
  than reporting nothing.
* IPHey's verdict slot is ``#hero-status`` / ``[class*='hero-status']``
  (verified live 2026-11-09; it sits at aria-label="Analyzing" while the
  check runs). Its score tiles show the placeholder "Temporary value"
  until the check completes, so a tile still showing placeholder text is
  reported "unreadable", never as a score.
* ``PageController.navigate`` has no navigation-timeout parameter (Playwright
  defaults to 30 s), so a very slow site can fail the navigate step even when
  ``load_timeout_s`` is larger. ``load_timeout_s`` still governs the
  ready-state wait after navigation and the HTTP timeout of the control call.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .launcher import BrowserControlError

# ---------------------------------------------------------------------------
# Site catalogue
# ---------------------------------------------------------------------------

#: A signal that cannot be read is reported with exactly this value.
UNREADABLE = "unreadable"

DEFAULT_SITE = "pixelscan"
DEFAULT_LOAD_TIMEOUT_S = 90
DEFAULT_SETTLE_TIMEOUT_S = 60
DEFAULT_POLL_INTERVAL_S = 2.0
DEFAULT_TEXT_MAX_CHARS = 20_000
#: Cap for a single signal's verbatim text (the element may hold a lot).
MAX_SIGNAL_CHARS = 500


@dataclass(frozen=True)
class SignalSpec:
    """One value to read verbatim from the site's displayed results.

    ``selectors`` are tried in order; the first element with non-empty text
    wins. ``reject_substrings`` are placeholder/loading texts: a match whose
    text contains one of them (case-insensitive) is reported as unreadable
    instead — a placeholder is not a result. They are best-effort and
    UNVERIFIED against the live sites (see the module docstring): a miss is
    reported as unreadable, never guessed.
    """

    key: str
    label: str
    selectors: tuple[str, ...]
    reject_substrings: tuple[str, ...] = ()


@dataclass(frozen=True)
class LeakTestSite:
    key: str
    name: str
    url: str
    signals: tuple[SignalSpec, ...] = ()
    # JS expression evaluated during the settle wait; when it returns True
    # the site's check is still running (e.g. a status element stuck on
    # "Analyzing"), so the page must NOT count as settled yet — text-length
    # alone cannot detect a stalled SPA. None = no busy probe for this site.
    busy_js: str | None = None


# Pixelscan's scan runs on /fingerprint-check (verified live 2026-11-09);
# the landing page runs no scan, so its verdict/score were always
# unreadable there. Pixelscan shows NO numeric score, so there is no score
# signal for it — see the module docstring.
_IPHEY_BUSY_JS = """(() => {
  const hero = document.querySelector('#hero-status, [class*="hero-status"]');
  if (hero && (hero.getAttribute('aria-label') || '').toLowerCase().includes('analyzing'))
    return true;
  return [...document.querySelectorAll('[class*="score-tile"]')].some(
    el => /temporary value|analyzing/i.test(el.innerText || ''));
})()"""

LEAK_TEST_SITES: dict[str, LeakTestSite] = {
    "pixelscan": LeakTestSite(
        key="pixelscan",
        name="PixelScan",
        url="https://pixelscan.net/fingerprint-check",
        signals=(
            SignalSpec(
                "verdict",
                "PixelScan verdict",
                (
                    "[class*='status-text']",
                    "[class*='status-error']",
                    "[class*='verdict']",
                    "[class*='result']",
                    "[data-testid*='verdict']",
                    "[data-testid*='result']",
                ),
            ),
        ),
    ),
    "iphey": LeakTestSite(
        key="iphey",
        name="IPHey",
        url="https://iphey.com",
        signals=(
            SignalSpec(
                "trust_score",
                "IPHey trust score",
                (
                    ".code-block.score-tile",
                    "[class*='trust']",
                    "[class*='score']",
                    "[data-testid*='score']",
                ),
                reject_substrings=(
                    "temporary value",
                    "analyzing",
                    "loading",
                    "calculating",
                ),
            ),
            SignalSpec(
                "verdict",
                "IPHey verdict",
                (
                    "#hero-status",
                    "[class*='hero-status']",
                    "[class*='verdict']",
                    "[class*='result']",
                    "[data-testid*='verdict']",
                ),
            ),
        ),
        busy_js=_IPHEY_BUSY_JS,
    ),
}


def list_sites() -> list[dict[str, str]]:
    """The leak-test sites this build knows, in catalogue order."""
    return [
        {"key": site.key, "name": site.name, "url": site.url} for site in LEAK_TEST_SITES.values()
    ]


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class LeakTestError(Exception):
    """A leak test could not run or finish; carries the HTTP status to use."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def _is_timeout_error(exc: BrowserControlError) -> bool:
    """True when a control failure is a timeout (HTTP 504, or a Playwright
    timeout surfaced as a 422 by the control server)."""
    if exc.status == 504:
        return True
    message = str(exc).lower()
    return exc.status == 422 and ("timeout" in message or "timed out" in message)


def _map_control_error(exc: BrowserControlError, what: str) -> LeakTestError:
    if _is_timeout_error(exc):
        return LeakTestError(f"Timed out while {what}: {exc}", status=504)
    return LeakTestError(f"Failed while {what}: {exc}", status=exc.status)


# ---------------------------------------------------------------------------
# JavaScript run in the page (read-only: no clicks, no typing, no mutation)
# ---------------------------------------------------------------------------

_READYSTATE_JS = "() => document.readyState"
_BODY_LENGTH_JS = "() => (document.body ? document.body.innerText.length : 0)"


def _signals_js(specs: tuple[SignalSpec, ...]) -> str:
    """JS that reads each signal's first matching element verbatim.

    Returns ``{key: {"selector": ..., "text": ...} | null}``; a null means no
    selector matched, which the service reports as unreadable.
    """
    wanted = {spec.key: list(spec.selectors) for spec in specs}
    return (
        "(() => {\n"
        f"  const wanted = {json.dumps(wanted)};\n"
        "  const out = {};\n"
        "  for (const [key, selectors] of Object.entries(wanted)) {\n"
        "    out[key] = null;\n"
        "    for (const sel of selectors) {\n"
        "      let el = null;\n"
        "      try { el = document.querySelector(sel); } catch (e) { continue; }\n"
        "      if (!el) continue;\n"
        "      const text = (el.innerText || el.textContent || '').trim();\n"
        f"      if (text) {{ out[key] = {{selector: sel, text: text.slice(0, {MAX_SIGNAL_CHARS})}}; break; }}\n"
        "    }\n"
        "  }\n"
        "  return out;\n"
        "})()"
    )


def _unwrap(result: Any) -> Any:
    """``control("evaluate", ...)`` returns ``{"result": <js value>}``."""
    if isinstance(result, dict) and "result" in result:
        return result["result"]
    return result


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


@dataclass
class LeakTestService:
    """Run a fingerprint leak test in a running profile's browser.

    ``launcher`` is the ``IBrowserLauncher`` (only ``is_running`` and
    ``control`` are used). ``sites`` overrides the catalogue, e.g. to add a
    site or point one at a mirror. ``sleep`` is injectable so tests can run
    without real delays.
    """

    launcher: Any
    sites: dict[str, LeakTestSite] = field(default_factory=lambda: dict(LEAK_TEST_SITES))
    load_timeout_s: float = DEFAULT_LOAD_TIMEOUT_S
    settle_timeout_s: float = DEFAULT_SETTLE_TIMEOUT_S
    poll_interval_s: float = DEFAULT_POLL_INTERVAL_S
    text_max_chars: int = DEFAULT_TEXT_MAX_CHARS
    sleep: Callable[[float], None] = time.sleep

    # -- catalogue ------------------------------------------------------

    def list_sites(self) -> list[dict[str, str]]:
        return [
            {"key": site.key, "name": site.name, "url": site.url} for site in self.sites.values()
        ]

    # -- main entry point -----------------------------------------------

    def run(
        self,
        profile_name: str,
        site: str = DEFAULT_SITE,
        *,
        load_timeout_s: float | None = None,
        settle_timeout_s: float | None = None,
        include_screenshot: bool = True,
    ) -> dict[str, Any]:
        """Navigate the profile's active tab to ``site`` and report what the
        site says. Raises ``LeakTestError`` (409: not running, 504: load
        timeout) or ``ValueError`` for an unknown site key."""
        started = time.monotonic()
        load_timeout = self.load_timeout_s if load_timeout_s is None else load_timeout_s
        settle_timeout = self.settle_timeout_s if settle_timeout_s is None else settle_timeout_s
        cfg = self.sites.get(site)
        if cfg is None:
            known = ", ".join(sorted(self.sites))
            raise ValueError(f"Unknown leak-test site '{site}' (known sites: {known})")
        if not self.launcher.is_running(profile_name):
            raise LeakTestError(
                f"Browser is not running for profile '{profile_name}'",
                status=409,
            )

        warnings: list[str] = []
        nav = self._navigate(profile_name, cfg, load_timeout)
        page_url = nav.get("url") if isinstance(nav, dict) else None
        page_title = nav.get("title") if isinstance(nav, dict) else None

        self._wait_for_load(profile_name, cfg, load_timeout, warnings)

        settled, settle_note = self._wait_for_settle(profile_name, cfg, settle_timeout, warnings)

        raw_text, truncated = self._read_text(profile_name, warnings)
        signals = self._read_signals(profile_name, cfg, warnings)

        screenshot_b64: str | None = None
        screenshot_error: str | None = None
        if include_screenshot:
            screenshot_b64, screenshot_error = self._take_screenshot(profile_name, warnings)

        degraded = (
            not settled
            or raw_text == ""
            or screenshot_error is not None
            or any(s["value"] == UNREADABLE for s in signals.values())
        )
        if any(s["value"] == UNREADABLE for s in signals.values()):
            unreadable = sorted(k for k, s in signals.items() if s["value"] == UNREADABLE)
            warnings.append(
                "Could not read from the site: "
                + ", ".join(unreadable)
                + " (the site's layout may have changed; see the page text "
                "and screenshot for the site's own result)."
            )

        return {
            "profile": profile_name,
            "site": cfg.key,
            "site_name": cfg.name,
            "site_url": cfg.url,
            "status": "partial" if degraded else "ok",
            "loaded": True,
            "settled": settled,
            "settle_note": settle_note,
            "page_url": page_url,
            "page_title": page_title,
            "raw_text": raw_text,
            "raw_text_truncated": truncated,
            "signals": signals,
            "screenshot_png_base64": screenshot_b64,
            "screenshot_error": screenshot_error,
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "duration_s": round(time.monotonic() - started, 2),
            "warnings": warnings,
        }

    # -- steps (each uses only navigate / text / evaluate / screenshot) ---

    def _navigate(
        self, profile_name: str, cfg: LeakTestSite, load_timeout: float
    ) -> dict[str, Any]:
        try:
            return self.launcher.control(
                profile_name,
                "navigate",
                {"url": cfg.url, "wait_until": "load"},
                timeout=load_timeout + 15,
            )
        except BrowserControlError as e:
            raise _map_control_error(e, f"loading {cfg.url}") from e

    def _evaluate(self, profile_name: str, script: str) -> Any:
        try:
            return _unwrap(self.launcher.control(profile_name, "evaluate", {"script": script}))
        except BrowserControlError as e:
            raise _map_control_error(e, "reading the page") from e

    def _wait_for_load(
        self,
        profile_name: str,
        cfg: LeakTestSite,
        load_timeout: float,
        warnings: list[str],
    ) -> None:
        """Wait until the page reports readyState complete (navigation
        already waited for the load event; this is a safety net for pages
        whose scripts keep the document loading)."""
        deadline = time.monotonic() + load_timeout
        while True:
            try:
                state = self._evaluate(profile_name, _READYSTATE_JS)
            except LeakTestError as e:
                if e.status == 504:
                    raise
                # A page that will not answer readyState may still be
                # readable; do not fail the whole test over this probe.
                warnings.append(f"Could not read document.readyState: {e}")
                return
            if state == "complete":
                return
            if time.monotonic() >= deadline:
                raise LeakTestError(
                    f"Timed out waiting for {cfg.url} to finish loading "
                    f"({load_timeout:g}s); the site may be slow or unreachable",
                    status=504,
                )
            self.sleep(self.poll_interval_s)

    def _wait_for_settle(
        self,
        profile_name: str,
        cfg: LeakTestSite,
        settle_timeout: float,
        warnings: list[str],
    ) -> tuple[bool, str | None]:
        """Wait until the page's visible text stops changing: leak-test
        sites run their checks in JavaScript after load, so a snapshot taken
        too early shows a spinner instead of a result. Two consecutive
        identical non-empty lengths count as settled. When the site defines
        ``busy_js`` (e.g. IPHey's "Analyzing" status), a busy result resets
        the settle comparison: text length alone cannot detect a stalled SPA
        whose spinner text never changes."""
        if settle_timeout <= 0:
            return True, "Settle check skipped (settle_timeout_s=0)"
        deadline = time.monotonic() + settle_timeout
        previous: int | None = None
        busy_check = cfg.busy_js is not None
        while True:
            if busy_check and cfg.busy_js is not None:
                try:
                    busy = self._evaluate(profile_name, cfg.busy_js)
                except LeakTestError as e:
                    if e.status == 504:
                        raise
                    warnings.append(f"Could not sample the site's busy state: {e}")
                    busy_check = False
                    busy = False
                if busy is True:
                    # Still analysing: never count this sample as settled.
                    previous = None
                    if time.monotonic() >= deadline:
                        return (
                            False,
                            "Page text was still changing after "
                            f"{settle_timeout:g}s; the result below may still be "
                            "loading — check the screenshot",
                        )
                    self.sleep(self.poll_interval_s)
                    continue
            try:
                length = self._evaluate(profile_name, _BODY_LENGTH_JS)
            except LeakTestError as e:
                if e.status == 504:
                    raise
                warnings.append(f"Could not sample page text length: {e}")
                return False, "Settle check failed; page text could not be sampled"
            length = length if isinstance(length, int) else 0
            if length and previous is not None and length == previous:
                return True, None
            previous = length
            if time.monotonic() >= deadline:
                return (
                    False,
                    "Page text was still changing after "
                    f"{settle_timeout:g}s; the result below may still be "
                    "loading — check the screenshot",
                )
            self.sleep(self.poll_interval_s)

    def _read_text(self, profile_name: str, warnings: list[str]) -> tuple[str, bool]:
        """The site's visible text, verbatim (never paraphrased)."""
        try:
            result = self.launcher.control(
                profile_name,
                "text",
                {"selector": "body", "max_chars": self.text_max_chars},
            )
        except BrowserControlError as e:
            warnings.append(f"Could not read page text: {e}")
            return "", False
        if not isinstance(result, dict):
            warnings.append("Could not read page text: unexpected result shape")
            return "", False
        return result.get("text", ""), bool(result.get("truncated", False))

    def _read_signals(
        self, profile_name: str, cfg: LeakTestSite, warnings: list[str]
    ) -> dict[str, dict[str, str | None]]:
        """One verbatim value per configured signal, or "unreadable"."""
        unreadable = {
            spec.key: {
                "label": spec.label,
                "value": UNREADABLE,
                "source": None,
                "reason": (
                    "No element matched the expected selectors; the site's layout may have changed"
                ),
            }
            for spec in cfg.signals
        }
        if not cfg.signals:
            return {}
        try:
            found = self._evaluate(profile_name, _signals_js(cfg.signals))
        except LeakTestError as e:
            for signal in unreadable.values():
                signal["reason"] = f"Result extraction failed: {e}"
            warnings.append(f"Could not extract results from the page: {e}")
            return unreadable
        if not isinstance(found, dict):
            warnings.append("Could not extract results: unexpected result shape")
            return unreadable
        out: dict[str, dict[str, str | None]] = {}
        for spec in cfg.signals:
            hit = found.get(spec.key)
            if isinstance(hit, dict) and hit.get("text"):
                text = str(hit["text"])
                rejected = next(
                    (r for r in spec.reject_substrings if r.lower() in text.lower()),
                    None,
                )
                if rejected is not None:
                    # Placeholder/loading text is not a result (e.g. IPHey
                    # tiles showing "Temporary value" with a 0 placeholder).
                    out[spec.key] = {
                        "label": spec.label,
                        "value": UNREADABLE,
                        "source": None,
                        "reason": (
                            "The matched element still shows placeholder/loading "
                            f"text ('{rejected}'); the site's check had not "
                            "completed"
                        ),
                    }
                    continue
                out[spec.key] = {
                    "label": spec.label,
                    "value": text,
                    "source": str(hit.get("selector")),
                    "reason": None,
                }
            else:
                out[spec.key] = unreadable[spec.key]
        return out

    def _take_screenshot(
        self, profile_name: str, warnings: list[str]
    ) -> tuple[str | None, str | None]:
        try:
            result = self.launcher.control(profile_name, "screenshot", {"full_page": False})
        except BrowserControlError as e:
            message = f"Could not take a screenshot: {e}"
            warnings.append(message)
            return None, message
        if not isinstance(result, dict) or not result.get("png_base64"):
            message = "Could not take a screenshot: unexpected result shape"
            warnings.append(message)
            return None, message
        return result["png_base64"], None
