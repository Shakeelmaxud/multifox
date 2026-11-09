"""Synchronizer: one mouse/keyboard driving several tiled profile windows.

A sync session picks one SOURCE profile (running) and one or more TARGET
profiles (running). Input events captured on the source -- mouse moves,
clicks, typing, keys, wheel -- are replayed to every target through the
existing ``BrowserLauncher.control`` path, so no new browser channel is
needed and no existing action changes.

Design: events are fed to a session through the API (POST
``/api/v1/sync/{id}/event``) and land on a per-session queue. A daemon
worker thread per session replays them. The API call returns as soon as
the event is queued; replay happens in the background so human-like
pauses never block the caller.

HUMAN-LIKE replay is the top requirement. A bot replays the same event
to every window at the same instant; this module never does that:

* every target gets its own random start delay (15-120 ms) before an
  event, so windows never move in lock-step;
* mouse movement is split into a per-target random number of small steps
  (5-15), each with its own small random pause, so the cursor glides
  along a slightly different path/timing in each window;
* typing is per keystroke with a random 40-180 ms delay, plus an
  occasional longer pause (300-700 ms), like a person thinking;
* a small random delay sits between events.

Per-target errors never kill a session: a failure on one target is
recorded in ``session.errors`` and replay continues on the others.

Only the ``IBrowserLauncher`` protocol is needed (``is_running`` and
``control``), so the service is unit-testable with fakes and no browser.
"""

from __future__ import annotations

import queue
import random
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# Event types the session accepts. Each maps to control actions on the
# target profiles (see _replay_to_target).
EVENT_TYPES = (
    "mouse_move",
    "click_at",
    "type",
    "key",
    "mouse_down",
    "mouse_up",
    "mouse_wheel",
    "key_down",
    "key_up",
)

# How many per-target errors to keep per session (newest first is not
# needed; the list is append-only and capped).
_MAX_ERRORS_PER_TARGET = 50


class SyncError(Exception):
    """Guard violation or unknown session; ``status`` is the HTTP status."""

    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


class Humanizer:
    """Randomised, human-like timing. One instance per manager.

    A ``random.Random`` can be injected (seeded in tests) so replay timing
    is deterministic where a test needs it; production uses a fresh one.
    """

    def __init__(self, rng: random.Random | None = None) -> None:
        self._rng = rng or random.Random()

    def target_delay(self) -> float:
        """Per-window stagger before an event: 15-120 ms."""
        return self._rng.uniform(0.015, 0.120)

    def step_count(self) -> int:
        """How many small steps a mouse move is split into: 5-15."""
        return self._rng.randint(5, 15)

    def step_delay(self) -> float:
        """Pause between mouse-move steps: 8-35 ms."""
        return self._rng.uniform(0.008, 0.035)

    def key_delay(self) -> float:
        """Pause between keystrokes: 40-180 ms, with an occasional
        longer thinking pause of 300-700 ms (about 1 in 12 keys)."""
        if self._rng.random() < 1 / 12:
            return self._rng.uniform(0.300, 0.700)
        return self._rng.uniform(0.040, 0.180)

    def hold_delay(self) -> float:
        """How long a mouse button / key is held: 30-120 ms."""
        return self._rng.uniform(0.030, 0.120)

    def inter_event_delay(self) -> float:
        """Pause between two events: 20-150 ms."""
        return self._rng.uniform(0.020, 0.150)


@dataclass
class SyncSession:
    """One source profile mirrored to one or more target profiles."""

    id: str
    source: str
    targets: list[str]
    launcher: Any  # IBrowserLauncher; Any keeps this module free of imports.
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    active: bool = True
    events_replayed: int = 0
    errors: dict[str, list[str]] = field(default_factory=dict)
    # Last known cursor position per target, for interpolating moves.
    last_pos: dict[str, tuple[float, float]] = field(default_factory=dict)
    queue: queue.Queue = field(default_factory=queue.Queue)
    stop_event: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None

    def status(self) -> dict[str, Any]:
        return {
            "session_id": self.id,
            "source": self.source,
            "targets": list(self.targets),
            "active": self.active,
            "events_replayed": self.events_replayed,
            "errors": {name: list(errs) for name, errs in self.errors.items()},
            "created_at": self.created_at,
        }


class SyncManager:
    """Owns sync sessions and replays queued events to their targets."""

    def __init__(
        self,
        rng: random.Random | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._humanizer = Humanizer(rng)
        self._sleep = sleep
        self._lock = threading.Lock()
        self._sessions: dict[str, SyncSession] = {}

    # --- session lifecycle ------------------------------------------------

    def start_session(self, source: str, targets: list[str], launcher: Any) -> SyncSession:
        """Create and start a session. Raises SyncError on any guard failure."""
        if not targets:
            raise SyncError("At least one target profile is required")
        if len(set(targets)) != len(targets):
            raise SyncError("Duplicate target profiles are not allowed")
        if source in targets:
            raise SyncError("The source profile cannot also be a target")
        if not launcher.is_running(source):
            raise SyncError(f"Source profile '{source}' is not running")
        for name in targets:
            if not launcher.is_running(name):
                raise SyncError(f"Target profile '{name}' is not running")
        with self._lock:
            busy = self._profiles_in_active_sessions()
            clash = [n for n in [source, *targets] if n in busy]
            if clash:
                raise SyncError(
                    "Profile(s) already in an active sync session: " + ", ".join(sorted(clash))
                )
            session = SyncSession(
                id=uuid.uuid4().hex[:12],
                source=source,
                targets=list(targets),
                launcher=launcher,
            )
            self._sessions[session.id] = session
        session.thread = threading.Thread(
            target=self._worker, args=(session,), name=f"sync-{session.id}", daemon=True
        )
        session.thread.start()
        return session

    def stop_session(self, session_id: str) -> SyncSession:
        """Stop a session cleanly; the worker drains nothing further."""
        session = self.get_session(session_id)
        session.active = False
        session.stop_event.set()
        if session.thread is not None and session.thread is not threading.current_thread():
            session.thread.join(timeout=5)
        return session

    def get_session(self, session_id: str) -> SyncSession:
        try:
            return self._sessions[session_id]
        except KeyError:
            raise SyncError(f"Unknown sync session '{session_id}'", status=404) from None

    def list_sessions(self) -> list[SyncSession]:
        with self._lock:
            return list(self._sessions.values())

    def _profiles_in_active_sessions(self) -> set[str]:
        busy: set[str] = set()
        for session in self._sessions.values():
            if session.active:
                busy.add(session.source)
                busy.update(session.targets)
        return busy

    # --- events -------------------------------------------------------------

    def enqueue_event(
        self, session_id: str, event_type: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        """Queue one event for replay. Returns the queued event (with id)."""
        if event_type not in EVENT_TYPES:
            raise SyncError(f"Unknown sync event type '{event_type}'", status=400)
        session = self.get_session(session_id)
        if not session.active:
            raise SyncError(f"Sync session '{session_id}' is stopped", status=409)
        event = {"id": uuid.uuid4().hex[:12], "type": event_type, "params": dict(params)}
        session.queue.put(event)
        return event

    # --- replay -------------------------------------------------------------

    def _worker(self, session: SyncSession) -> None:
        while not session.stop_event.is_set():
            try:
                event = session.queue.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                self._process_event(session, event)
            finally:
                session.queue.task_done()
            self._sleep(self._humanizer.inter_event_delay())

    def _process_event(self, session: SyncSession, event: dict[str, Any]) -> None:
        """Replay one event to every target; one target's error never
        stops the others. Errors are recorded per target on the session."""
        for target in session.targets:
            try:
                self._replay_to_target(session, target, event)
            except Exception as e:  # noqa: BLE001 - record and continue
                errs = session.errors.setdefault(target, [])
                errs.append(f"{event['type']}: {type(e).__name__}: {e}")
                del errs[_MAX_ERRORS_PER_TARGET:]
        session.events_replayed += 1

    def _replay_to_target(self, session: SyncSession, target: str, event: dict[str, Any]) -> None:
        """Replay one event to one target with human-like timing."""
        etype = event["type"]
        params = event["params"]
        control = session.launcher.control
        human = self._humanizer
        sleep = self._sleep

        # Every target starts on its own random offset: windows never
        # move in lock-step.
        sleep(human.target_delay())

        if etype == "mouse_move":
            self._move_to(session, target, float(params["x"]), float(params["y"]))
        elif etype == "click_at":
            self._move_to(session, target, float(params["x"]), float(params["y"]))
            control(target, "mouse_down", {})
            sleep(human.hold_delay())
            control(target, "mouse_up", {})
        elif etype == "type":
            selector = params.get("selector")
            if selector:
                control(target, "click", {"selector": selector})
            text = str(params.get("text", ""))
            for i, ch in enumerate(text):
                control(target, "keyboard_type", {"text": ch})
                if i < len(text) - 1:
                    sleep(human.key_delay())
        elif etype == "key":
            key = str(params["key"])
            control(target, "key_down", {"key": key})
            sleep(human.hold_delay())
            control(target, "key_up", {"key": key})
        elif etype == "mouse_down":
            control(target, "mouse_down", {})
        elif etype == "mouse_up":
            control(target, "mouse_up", {})
        elif etype == "mouse_wheel":
            control(
                target,
                "mouse_wheel",
                {
                    "delta_x": float(params.get("delta_x", 0)),
                    "delta_y": float(params.get("delta_y", 0)),
                },
            )
        elif etype == "key_down":
            control(target, "key_down", {"key": str(params["key"])})
        elif etype == "key_up":
            control(target, "key_up", {"key": str(params["key"])})
        else:  # pragma: no cover - enqueue_event already rejects these
            raise SyncError(f"Unknown sync event type '{etype}'", status=400)

    def _move_to(self, session: SyncSession, target: str, x: float, y: float) -> None:
        """Glide the cursor to (x, y) in a random number of small steps
        with a small random pause between steps. The step count differs
        per target, so each window traces a slightly different motion."""
        control = session.launcher.control
        human = self._humanizer
        sleep = self._sleep
        start = session.last_pos.get(target)
        steps = human.step_count()
        if start is None:
            # No known position: one gradual move from wherever the
            # cursor currently is; Playwright interpolates from there.
            control(target, "mouse_move", {"x": x, "y": y, "steps": steps})
        else:
            x0, y0 = start
            for i in range(1, steps + 1):
                frac = i / steps
                control(
                    target,
                    "mouse_move",
                    {"x": x0 + (x - x0) * frac, "y": y0 + (y - y0) * frac, "steps": 1},
                )
                if i < steps:
                    sleep(human.step_delay())
        session.last_pos[target] = (x, y)


_MANAGER: SyncManager | None = None
_MANAGER_LOCK = threading.Lock()


def get_sync_manager() -> SyncManager:
    """Process-wide singleton used by the API routes."""
    global _MANAGER
    if _MANAGER is None:
        with _MANAGER_LOCK:
            if _MANAGER is None:
                _MANAGER = SyncManager()
    return _MANAGER
