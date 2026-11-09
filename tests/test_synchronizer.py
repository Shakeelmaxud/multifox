"""Unit tests for the synchronizer and the new mouse/keyboard control actions.

Everything runs against fakes -- no real browser, no network. Timing is
made deterministic with a seeded ``random.Random`` and a recording
no-op sleep, so the human-like randomisation can be asserted exactly.
"""

import asyncio
import random
import time

import pytest

from src.services.browser.control import PageController
from src.services.browser.synchronizer import (
    EVENT_TYPES,
    SyncError,
    SyncManager,
)

# ---------------------------------------------------------------------------
# Fakes for PageController (new control actions)
# ---------------------------------------------------------------------------


class FakeMouse:
    def __init__(self):
        self.calls: list[tuple] = []

    async def move(self, x, y, steps=1):
        self.calls.append(("move", x, y, steps))

    async def down(self):
        self.calls.append(("down",))

    async def up(self):
        self.calls.append(("up",))

    async def wheel(self, delta_x, delta_y):
        self.calls.append(("wheel", delta_x, delta_y))

    async def click(self, x, y):
        self.calls.append(("click", x, y))


class FakeKeyboard:
    def __init__(self):
        self.calls: list[tuple] = []

    async def down(self, key):
        self.calls.append(("down", key))

    async def up(self, key):
        self.calls.append(("up", key))

    async def type(self, text):
        self.calls.append(("type", text))

    async def press(self, key):
        self.calls.append(("press", key))


class FakePage:
    def __init__(self):
        self.url = "about:blank"
        self.mouse = FakeMouse()
        self.keyboard = FakeKeyboard()

    def is_closed(self):
        return False

    async def title(self):
        return "T"


class FakeContext:
    def __init__(self):
        self.pages = [FakePage()]

    async def new_page(self):
        page = FakePage()
        self.pages.append(page)
        return page


def run(coro):
    return asyncio.run(coro)


def test_new_control_actions_dispatch():
    """mouse_move / mouse_down / mouse_up / mouse_wheel / key_down / key_up
    are gated by ACTIONS and reach Playwright's mouse/keyboard."""
    ctx = FakeContext()
    c = PageController(ctx)
    page = ctx.pages[0]

    run(c.dispatch("mouse_move", {"x": 10, "y": 20, "steps": 4}))
    assert page.mouse.calls == [("move", 10, 20, 4)]
    run(c.dispatch("mouse_down", {}))
    run(c.dispatch("mouse_up", {}))
    run(c.dispatch("mouse_wheel", {"delta_x": 0, "delta_y": -120}))
    run(c.dispatch("key_down", {"key": "Shift"}))
    run(c.dispatch("key_up", {"key": "Shift"}))
    assert page.mouse.calls == [
        ("move", 10, 20, 4),
        ("down",),
        ("up",),
        ("wheel", 0, -120),
    ]
    assert page.keyboard.calls == [("down", "Shift"), ("up", "Shift")]


def test_mouse_move_steps_floor_is_one():
    ctx = FakeContext()
    c = PageController(ctx)
    run(c.dispatch("mouse_move", {"x": 1, "y": 2, "steps": 0}))
    assert ctx.pages[0].mouse.calls == [("move", 1, 2, 1)]


# ---------------------------------------------------------------------------
# Fakes for SyncManager
# ---------------------------------------------------------------------------


class LauncherError(Exception):
    pass


class FakeLauncher:
    """Records control calls; ``fail_for`` names raise on every call."""

    def __init__(self, running):
        self.running = set(running)
        self.calls: list[tuple[str, str, dict]] = []
        self.fail_for: set[str] = set()

    def is_running(self, name):
        return name in self.running

    def control(self, name, action, params):
        if name in self.fail_for:
            raise LauncherError(f"browser for '{name}' stopped responding")
        self.calls.append((name, action, dict(params)))
        return {"ok": True}


class FakeSleep:
    """Records every requested delay; never actually sleeps."""

    def __init__(self):
        self.durations: list[float] = []

    def __call__(self, seconds):
        self.durations.append(seconds)


def make_manager(seed=7):
    return SyncManager(rng=random.Random(seed), sleep=FakeSleep())


def calls_for(launcher, name, action=None):
    return [c for c in launcher.calls if c[0] == name and (action is None or c[1] == action)]


# ---------------------------------------------------------------------------
# Session guards
# ---------------------------------------------------------------------------


def test_start_session_guards():
    m = make_manager()
    launcher = FakeLauncher({"src", "a", "b"})

    with pytest.raises(SyncError, match="not running"):
        m.start_session("ghost", ["a"], launcher)
    with pytest.raises(SyncError, match="not running"):
        m.start_session("src", ["ghost"], launcher)
    with pytest.raises(SyncError, match="At least one target"):
        m.start_session("src", [], launcher)
    with pytest.raises(SyncError, match="Duplicate"):
        m.start_session("src", ["a", "a"], launcher)
    with pytest.raises(SyncError, match="cannot also be a target"):
        m.start_session("src", ["a", "src"], launcher)

    s = m.start_session("src", ["a"], launcher)
    try:
        # No profile may be in two sessions at once, as source or target.
        with pytest.raises(SyncError, match="already in an active sync session"):
            m.start_session("src", ["b"], launcher)
        with pytest.raises(SyncError, match="already in an active sync session"):
            m.start_session("b", ["a"], launcher)
    finally:
        m.stop_session(s.id)

    # After stopping, the profiles are free again.
    s2 = m.start_session("src", ["a", "b"], launcher)
    m.stop_session(s2.id)
    assert not s2.active


def test_unknown_session_and_stopped_enqueue():
    m = make_manager()
    launcher = FakeLauncher({"src", "a"})
    with pytest.raises(SyncError, match="Unknown sync session"):
        m.get_session("nope")
    with pytest.raises(SyncError, match="Unknown sync session"):
        m.stop_session("nope")
    with pytest.raises(SyncError, match="Unknown sync event"):
        m.enqueue_event("nope", "bogus", {})

    s = m.start_session("src", ["a"], launcher)
    with pytest.raises(SyncError, match="Unknown sync event"):
        m.enqueue_event(s.id, "bogus", {})
    m.stop_session(s.id)
    with pytest.raises(SyncError, match="stopped"):
        m.enqueue_event(s.id, "mouse_move", {"x": 1, "y": 2})


def test_session_status_shape():
    m = make_manager()
    launcher = FakeLauncher({"src", "a"})
    s = m.start_session("src", ["a"], launcher)
    try:
        status = s.status()
        assert status["source"] == "src"
        assert status["targets"] == ["a"]
        assert status["active"] is True
        assert status["events_replayed"] == 0
        assert status["errors"] == {}
        assert status["created_at"]
    finally:
        m.stop_session(s.id)


# ---------------------------------------------------------------------------
# Human-like replay
# ---------------------------------------------------------------------------


def _prime_positions(m, launcher, session):
    """Replay one move so every target has a known cursor position."""
    m._process_event(session, {"id": "e0", "type": "mouse_move", "params": {"x": 0, "y": 0}})
    launcher.calls.clear()
    m._sleep.durations.clear()


def test_mouse_move_uses_multiple_steps():
    """A replayed move is split into several small steps, not one jump."""
    m = make_manager()
    launcher = FakeLauncher({"src", "a", "b"})
    s = m.start_session("src", ["a", "b"], launcher)
    try:
        _prime_positions(m, launcher, s)
        m._process_event(s, {"id": "e1", "type": "mouse_move", "params": {"x": 100, "y": 50}})
        for name in ("a", "b"):
            moves = calls_for(launcher, name, "mouse_move")
            assert len(moves) > 1, f"{name}: expected several steps, got {len(moves)}"
            assert 5 <= len(moves) <= 15
            # Steps interpolate from (0, 0) to (100, 50); last step lands there.
            assert moves[-1][2] == {"x": 100.0, "y": 50.0, "steps": 1}
            xs = [c[2]["x"] for c in moves]
            assert xs == sorted(xs), "steps must move monotonically towards x=100"
    finally:
        m.stop_session(s.id)


def test_per_window_timing_offsets_differ():
    """Each target gets its own random delays: no identical timestamps
    across windows, and every delay stays inside the human range."""
    m = make_manager(seed=7)
    launcher = FakeLauncher({"src", "a", "b"})
    s = m.start_session("src", ["a", "b"], launcher)
    try:
        _prime_positions(m, launcher, s)
        m._process_event(s, {"id": "e1", "type": "mouse_move", "params": {"x": 100, "y": 50}})
        moves_a = len(calls_for(launcher, "a", "mouse_move"))
        moves_b = len(calls_for(launcher, "b", "mouse_move"))
        # Sleeps are recorded in replay order: target A fully, then B.
        # Each target sleeps once to start + once between steps.
        sleeps = m._sleep.durations
        assert len(sleeps) == moves_a + moves_b
        sleeps_a, sleeps_b = sleeps[:moves_a], sleeps[moves_a:]
        # The per-window start offsets (first sleep per target) differ...
        assert sleeps_a[0] != sleeps_b[0]
        # ...and the two delay sequences are not identical overall.
        assert sleeps_a != sleeps_b
        # All delays are small human pauses, never 0 and never huge.
        assert all(0.008 <= d <= 0.120 for d in sleeps)
    finally:
        m.stop_session(s.id)


def test_typing_delays_vary_per_keystroke():
    """Typing replays one key at a time with a random pause between keys."""
    m = make_manager(seed=11)
    launcher = FakeLauncher({"src", "a"})
    s = m.start_session("src", ["a"], launcher)
    try:
        m._process_event(s, {"id": "e1", "type": "type", "params": {"text": "hello"}})
        typed = calls_for(launcher, "a", "keyboard_type")
        assert [c[2]["text"] for c in typed] == list("hello")
        # Sleeps: 1 target offset + 4 between-keystroke pauses.
        sleeps = m._sleep.durations
        assert len(sleeps) == 5
        key_delays = sleeps[1:]
        assert len(set(key_delays)) > 1, "keystroke delays must vary"
        assert all(0.04 <= d <= 0.70 for d in key_delays)
    finally:
        m.stop_session(s.id)


def test_click_replay_moves_then_presses():
    """A click glides the cursor there, then presses and releases."""
    m = make_manager(seed=3)
    launcher = FakeLauncher({"src", "a"})
    s = m.start_session("src", ["a"], launcher)
    try:
        _prime_positions(m, launcher, s)
        m._process_event(s, {"id": "e1", "type": "click_at", "params": {"x": 40, "y": 30}})
        moves = calls_for(launcher, "a", "mouse_move")
        downs = calls_for(launcher, "a", "mouse_down")
        ups = calls_for(launcher, "a", "mouse_up")
        assert len(moves) > 1 and len(downs) == 1 and len(ups) == 1
        assert moves[-1][2]["x"] == 40.0 and moves[-1][2]["y"] == 30.0
        # Order: all moves, then down, then up.
        kinds = [c[1] for c in launcher.calls]
        assert kinds.index("mouse_down") > kinds.index("mouse_move")
        assert kinds.index("mouse_up") > kinds.index("mouse_down")
    finally:
        m.stop_session(s.id)


def test_key_and_wheel_events():
    m = make_manager(seed=5)
    launcher = FakeLauncher({"src", "a"})
    s = m.start_session("src", ["a"], launcher)
    try:
        m._process_event(s, {"id": "e1", "type": "key", "params": {"key": "Enter"}})
        m._process_event(
            s, {"id": "e2", "type": "mouse_wheel", "params": {"delta_x": 0, "delta_y": -240}}
        )
        m._process_event(s, {"id": "e3", "type": "key_down", "params": {"key": "Control"}})
        m._process_event(s, {"id": "e4", "type": "key_up", "params": {"key": "Control"}})
        kinds = [(c[1], c[2]) for c in launcher.calls]
        assert kinds == [
            ("key_down", {"key": "Enter"}),
            ("key_up", {"key": "Enter"}),
            ("mouse_wheel", {"delta_x": 0.0, "delta_y": -240.0}),
            ("key_down", {"key": "Control"}),
            ("key_up", {"key": "Control"}),
        ]
    finally:
        m.stop_session(s.id)


# ---------------------------------------------------------------------------
# Fault isolation + queue/worker path
# ---------------------------------------------------------------------------


def test_error_in_one_target_does_not_stop_others():
    """A failing target is recorded in session.errors; the other target
    still gets the event and the session stays alive."""
    m = make_manager(seed=9)
    launcher = FakeLauncher({"src", "a", "b"})
    launcher.fail_for = {"b"}
    s = m.start_session("src", ["a", "b"], launcher)
    try:
        m._process_event(s, {"id": "e1", "type": "click_at", "params": {"x": 5, "y": 5}})
        assert calls_for(launcher, "a", "mouse_down"), "healthy target must get the click"
        assert calls_for(launcher, "b") == []
        assert "b" in s.errors and s.errors["b"]
        assert "click_at" in s.errors["b"][0]
        assert s.active and s.events_replayed == 1

        # A later event still reaches the healthy target.
        launcher.calls.clear()
        m._process_event(s, {"id": "e2", "type": "mouse_move", "params": {"x": 9, "y": 9}})
        assert calls_for(launcher, "a", "mouse_move")
        assert len(s.errors["b"]) == 2
    finally:
        m.stop_session(s.id)


def test_enqueue_replays_via_worker_thread():
    """Events posted through the queue are replayed asynchronously."""
    m = make_manager(seed=13)
    launcher = FakeLauncher({"src", "a"})
    s = m.start_session("src", ["a"], launcher)
    try:
        event = m.enqueue_event(s.id, "mouse_move", {"x": 10, "y": 10})
        assert event["type"] == "mouse_move" and event["id"]
        deadline = time.time() + 2
        while s.events_replayed == 0 and time.time() < deadline:
            time.sleep(0.01)
        assert s.events_replayed == 1
        assert calls_for(launcher, "a", "mouse_move")
    finally:
        m.stop_session(s.id)


def test_event_types_covered():
    """Every event type the API advertises is accepted by the manager."""
    assert set(EVENT_TYPES) == {
        "mouse_move",
        "click_at",
        "type",
        "key",
        "mouse_down",
        "mouse_up",
        "mouse_wheel",
        "key_down",
        "key_up",
    }
