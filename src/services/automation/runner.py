"""Run an RPA template against a running profile.

The runner only ever calls the existing page-control actions through a
launcher-like object (``is_running`` + ``control``) — it never talks to a
browser itself, so it can be tested with a fake launcher.

Rules the runner follows:

* The profile **must already be running**. A stopped profile is a clear
  error, not an auto-launch: launching changes browser state, needs the
  profile manager and takes up to 90 seconds, and silently starting a
  browser the user did not ask for would be a surprise. Start the profile
  first (``POST /api/v1/browser/{name}/start``), then run the template.
* Steps run in order and stop at the first failure. The failing step is
  reported with its error; every step after it is marked ``skipped``.
  Exception: a ``navigate`` step interrupted by another navigation (the
  tab is still settling from a run that just ended) is retried once after
  a short settle delay before it counts as a failure.
* Every step is timed and recorded in the run log, which is returned to
  the caller and persisted as JSON under ``DATA_DIR/rpa_runs/<run_id>.json``
  so a finished run can be fetched later.
* ``screenshot`` steps save the PNG to ``DATA_DIR/rpa_screenshots/`` and
  record the file path in the log — the base64 image is deliberately not
  kept in the log, so logs stay small.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import pathlib
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Protocol

from ...core.config import DATA_DIR
from .templates import validate_template

logger = logging.getLogger("automation.runner")

DEFAULT_CONTROL_TIMEOUT = 60.0  # seconds, for steps without their own timeout
#: A navigate that collides with the previous run's navigation (e.g. the tab
#: is still on a Chrome error page from a run that just ended) is retried
#: once after this settle delay, instead of failing the whole run.
NAVIGATE_RETRY_SETTLE_S = 0.5


class RunnerError(Exception):
    """The run could not start (e.g. the profile is not running)."""


class LauncherLike(Protocol):
    def is_running(self, profile_name: str) -> bool: ...

    def control(
        self,
        profile_name: str,
        action: str,
        params: dict[str, Any] | None = None,
        timeout: float = 60,
    ) -> Any: ...


RunLog = dict[str, Any]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _control_timeout(step: dict[str, Any]) -> float:
    """Seconds to allow the control call: the step's own timeout plus slack."""
    timeout_ms = step.get("timeout")
    if isinstance(timeout_ms, int) and not isinstance(timeout_ms, bool):
        return min(timeout_ms / 1000 + 10, 130)
    return DEFAULT_CONTROL_TIMEOUT


class TemplateRunner:
    """Executes a validated template against one running profile."""

    def __init__(
        self,
        launcher: LauncherLike,
        screenshots_dir: str | pathlib.Path | None = None,
        runs_dir: str | pathlib.Path | None = None,
    ) -> None:
        self.launcher = launcher
        self.screenshots_dir = pathlib.Path(
            screenshots_dir or pathlib.Path(DATA_DIR) / "rpa_screenshots"
        )
        self.runs_dir = pathlib.Path(runs_dir or pathlib.Path(DATA_DIR) / "rpa_runs")

    # -- public --------------------------------------------------------------

    def run(self, template: dict[str, Any], profile_name: str) -> RunLog:
        """Run ``template`` against ``profile_name`` and return the run log.

        Raises RunnerError when the profile is not running. A failure
        *during* the run does not raise: it is recorded in the log, whose
        ``status`` is then ``"failed"``.
        """
        # "builtin" is store metadata, not part of the template document.
        if isinstance(template, dict):
            template = {k: v for k, v in template.items() if k != "builtin"}
        template = validate_template(template)
        if not self.launcher.is_running(profile_name):
            raise RunnerError(
                f"Profile '{profile_name}' is not running — start it before running a template"
            )

        run_id = uuid.uuid4().hex[:12]
        log: RunLog = {
            "run_id": run_id,
            "template": template["name"],
            "profile": profile_name,
            "status": "completed",
            "started_at": _now_iso(),
            "finished_at": None,
            "steps": [],
            "error": None,
        }
        failed = False
        for index, step in enumerate(template["steps"]):
            if failed:
                log["steps"].append(
                    {"index": index, "type": step["type"], "status": "skipped", "elapsed_ms": 0}
                )
                continue
            entry: dict[str, Any] = {
                "index": index,
                "type": step["type"],
                "status": "ok",
                "elapsed_ms": 0,
            }
            started = time.monotonic()
            try:
                entry["result"] = self._execute_step(step, profile_name, run_id, index)
            except Exception as e:  # control errors, bad PNG data, ...
                entry["status"] = "failed"
                entry["error"] = f"{type(e).__name__}: {e}"
                log["status"] = "failed"
                log["error"] = entry["error"]
                failed = True
                logger.warning(
                    "RPA run %s: step %d (%s) failed: %s", run_id, index, step["type"], e
                )
            finally:
                entry["elapsed_ms"] = round((time.monotonic() - started) * 1000)
            log["steps"].append(entry)
        log["finished_at"] = _now_iso()
        self._persist(log)
        return log

    def get_run(self, run_id: str) -> RunLog | None:
        """A persisted run log, or None when the run id is unknown."""
        return get_run(run_id, self.runs_dir)

    def list_runs(self) -> list[dict[str, Any]]:
        """One-line summaries of persisted runs, newest first."""
        return list_runs(self.runs_dir)

    # -- steps ---------------------------------------------------------------

    def _execute_step(
        self, step: dict[str, Any], profile_name: str, run_id: str, index: int
    ) -> Any:
        step_type = step["type"]
        control = self.launcher.control
        timeout = _control_timeout(step)
        if step_type == "navigate":
            params = {"url": step["url"], "wait_until": step["wait_until"]}
            try:
                return control(profile_name, "navigate", params, timeout=timeout)
            except Exception as e:
                # Back-to-back runs can collide when the tab is still on a
                # Chrome error page from the previous run: Playwright
                # reports "Navigation ... is interrupted by another
                # navigation". One retry after a short settle is enough;
                # anything else fails the step as before.
                message = str(e).lower()
                if "interrupted" in message and "navigation" in message:
                    logger.warning(
                        "RPA run %s: navigate interrupted, retrying once after %.1fs",
                        run_id,
                        NAVIGATE_RETRY_SETTLE_S,
                    )
                    time.sleep(NAVIGATE_RETRY_SETTLE_S)
                    return control(profile_name, "navigate", params, timeout=timeout)
                raise
        if step_type == "wait":
            time.sleep(step["seconds"])
            return {"slept_seconds": step["seconds"]}
        if step_type == "wait_for":
            return control(
                profile_name,
                "wait_for",
                {"selector": step["selector"], "timeout": step["timeout"]},
                timeout=timeout,
            )
        if step_type == "click":
            return control(
                profile_name,
                "click",
                {"selector": step["selector"], "timeout": step["timeout"]},
                timeout=timeout,
            )
        if step_type == "type":
            return control(
                profile_name,
                "type",
                {
                    "selector": step["selector"],
                    "text": step["text"],
                    "submit": step["submit"],
                    "clear": step["clear"],
                    "timeout": step["timeout"],
                },
                timeout=timeout,
            )
        if step_type == "press":
            params: dict[str, Any] = {"key": step["key"]}
            if step.get("selector"):
                params["selector"] = step["selector"]
            return control(profile_name, "press", params, timeout=timeout)
        if step_type == "scroll":
            script = f"() => {{ window.scrollBy(0, {step['pixels']}); return window.scrollY; }}"
            return control(profile_name, "evaluate", {"script": script}, timeout=timeout)
        if step_type == "screenshot":
            result = control(
                profile_name,
                "screenshot",
                {"full_page": step["full_page"]},
                timeout=timeout,
            )
            return self._save_screenshot(result, run_id, index)
        if step_type == "evaluate":
            return control(
                profile_name,
                "evaluate",
                {"script": step["script"]},
                timeout=timeout,
            )
        # validate_template already rejects unknown types; this is defensive.
        raise RunnerError(f"Unknown step type '{step_type}'")

    def _save_screenshot(self, result: Any, run_id: str, index: int) -> dict[str, Any]:
        if not isinstance(result, dict) or "png_base64" not in result:
            raise RunnerError("screenshot step did not return image data")
        try:
            png = base64.b64decode(result["png_base64"], validate=True)
        except (binascii.Error, ValueError) as e:
            raise RunnerError(f"screenshot step returned invalid image data: {e}") from e
        self.screenshots_dir.mkdir(parents=True, exist_ok=True)
        path = self.screenshots_dir / f"{run_id}_step{index}.png"
        path.write_bytes(png)
        return {
            "path": str(path),
            "url": result.get("url"),
            "title": result.get("title"),
        }

    # -- persistence ---------------------------------------------------------

    def _persist(self, log: RunLog) -> None:
        try:
            self.runs_dir.mkdir(parents=True, exist_ok=True)
            (self.runs_dir / f"{log['run_id']}.json").write_text(
                json.dumps(log, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        except OSError as e:
            logger.warning("Could not persist RPA run log %s: %s", log["run_id"], e)


# -- module-level helpers (operate on a runs dir) ----------------------------


def get_run(run_id: str, runs_dir: str | pathlib.Path | None = None) -> RunLog | None:
    directory = pathlib.Path(runs_dir or pathlib.Path(DATA_DIR) / "rpa_runs")
    path = directory / f"{run_id}.json"
    if not path.is_file() or ".." in run_id or "/" in run_id or "\\" in run_id:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def list_runs(runs_dir: str | pathlib.Path | None = None) -> list[dict[str, Any]]:
    directory = pathlib.Path(runs_dir or pathlib.Path(DATA_DIR) / "rpa_runs")
    if not directory.is_dir():
        return []
    summaries = []
    for path in sorted(directory.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            log = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        summaries.append(
            {
                "run_id": log.get("run_id", path.stem),
                "template": log.get("template"),
                "profile": log.get("profile"),
                "status": log.get("status"),
                "started_at": log.get("started_at"),
                "finished_at": log.get("finished_at"),
                "steps": len(log.get("steps", [])),
                "error": log.get("error"),
            }
        )
    return summaries
