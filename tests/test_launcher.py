import threading

import pytest

from src.models.profile import Profile
from src.services.browser import launcher as launcher_mod
from src.services.browser.launcher import BrowserLauncher, ProfileBusyError
from src.ui.actions.browser import launch_or_stop
from src.ui.state import AppState


class FakeProc:
    def poll(self):
        return None


class FakeDeadProc:
    """A runner that already exited (poll() != None) — its browser may live on."""

    def poll(self):
        return 0


def test_second_launch_with_dead_runner_and_orphaned_browser_is_blocked(bl, monkeypatch):
    """The duplicate-launch bug (SHAKEEL, 2026-11-10): the runner died
    but its Chrome window stayed open; a second Launch click must NOT
    spawn another browser — exactly one spawn, second launch refused,
    profile still reported running."""
    # No browser exists before the first launch; the orphan appears only
    # once the (dead) runner has spawned it.
    orphaned = {"yes": False}

    def fake_scan(d):
        return [4242] if orphaned["yes"] else []

    monkeypatch.setattr(launcher_mod, "find_browser_pids", fake_scan)

    def spawn_dead(profile):
        bl.spawned.append(profile.name)
        orphaned["yes"] = True
        return FakeDeadProc()

    monkeypatch.setattr(launcher_mod, "spawn_browser", spawn_dead)
    assert bl.start_thread(Profile(name="p"), lambda m: None) is True
    assert bl.is_running("p") is True
    assert bl.start_thread(Profile(name="p"), lambda m: None) is False
    assert bl.spawned == ["p"]


def test_second_launch_after_clean_runner_death_spawns_again(bl, monkeypatch):
    """No orphaned browser behind the dead runner: relaunch is allowed."""
    monkeypatch.setattr(launcher_mod, "find_browser_pids", lambda d: [])
    calls = {"n": 0}

    def spawn(profile):
        calls["n"] += 1
        bl.spawned.append(profile.name)
        return FakeDeadProc() if calls["n"] == 1 else FakeProc()

    monkeypatch.setattr(launcher_mod, "spawn_browser", spawn)
    assert bl.start_thread(Profile(name="p"), lambda m: None) is True
    assert bl.is_running("p") is False
    assert bl.start_thread(Profile(name="p"), lambda m: None) is True
    assert bl.spawned == ["p", "p"]
    assert bl.is_running("p") is True


def test_stop_kills_orphaned_browser(bl, monkeypatch):
    """No runner session, but a browser still owns the profile dir:
    Stop must kill it by PID instead of reporting 'not running'."""
    killed = []
    monkeypatch.setattr(launcher_mod, "find_browser_pids", lambda d: [4242])
    monkeypatch.setattr(launcher_mod, "kill_process_tree", lambda pid: killed.append(pid))
    assert bl.stop_profile("p") is True
    assert killed == [4242]
    monkeypatch.setattr(launcher_mod, "find_browser_pids", lambda d: [])
    assert bl.stop_profile("p") is False
    assert killed == [4242]


@pytest.fixture
def bl(monkeypatch):
    spawned = []

    def spawn(profile):
        spawned.append(profile.name)
        return FakeProc()

    monkeypatch.setattr(launcher_mod, "spawn_browser", spawn)
    monkeypatch.setattr(launcher_mod, "wait_for_exit", lambda *a: None)
    b = BrowserLauncher()
    monkeypatch.setattr(b, "_monitor_process", lambda *a: None)
    b.spawned = spawned
    yield b
    # Fake processes must not reach terminate() at interpreter exit.
    b._active_sessions.clear()


def test_second_launch_returns_false_without_callbacks(bl):
    calls = []
    assert bl.start_thread(Profile(name="p"), lambda m: None) is True
    started = bl.start_thread(
        Profile(name="p"),
        lambda m: None,
        on_start=lambda: calls.append("start"),
        on_stop=lambda: calls.append("stop"),
    )
    assert started is False
    assert calls == []
    assert bl.spawned == ["p"]


def test_concurrent_launches_spawn_one_browser(bl, monkeypatch):
    entered, release = threading.Event(), threading.Event()

    def slow_spawn(profile):
        entered.set()
        release.wait(5)
        bl.spawned.append(profile.name)
        return FakeProc()

    monkeypatch.setattr(launcher_mod, "spawn_browser", slow_spawn)
    first = threading.Thread(target=bl.start_thread, args=(Profile(name="p"), lambda m: None))
    first.start()
    assert entered.wait(5)
    try:
        with pytest.raises(ProfileBusyError):
            bl.start_thread(Profile(name="p"), lambda m: None)
    finally:
        release.set()
        first.join(5)
    assert bl.spawned == ["p"]
    assert bl.is_running("p")


def test_failed_spawn_releases_the_profile(bl, monkeypatch):
    def broken(profile):
        raise OSError("no runner")

    monkeypatch.setattr(launcher_mod, "spawn_browser", broken)
    stopped = []
    assert bl.start_thread(Profile(name="p"), lambda m: None, on_stop=lambda: stopped.append(1))
    assert stopped == [1]
    with bl.exclusive("p"):
        pass


class _Profiles:
    def __init__(self, *names):
        self.profiles = {n: Profile(name=n) for n in names}


def test_ui_click_does_not_stay_loading_when_launched_elsewhere(bl, monkeypatch):
    state = AppState()
    # The API launched the profile between the UI's is_running check and its
    # start_thread call.
    monkeypatch.setattr(bl, "is_running", lambda name: False)
    bl.start_thread(Profile(name="p"), lambda m: None)

    launch_or_stop("p", _Profiles("p"), bl, state, lambda m: None)

    assert not state.is_loading("p")
    assert "p" not in state.failed
    assert bl.spawned == ["p"]


def test_a_raising_callback_does_not_leave_the_profile_busy(bl):
    def boom():
        raise RuntimeError("UI gone")

    with pytest.raises(RuntimeError):
        bl.start_thread(Profile(name="p"), lambda m: None, on_start=boom)
    with bl.exclusive("p"):
        pass
    assert bl.spawned == []


def test_an_old_session_ending_keeps_the_newer_launch(bl, monkeypatch):
    exits = []
    monkeypatch.setattr(
        launcher_mod, "wait_for_exit", lambda proc, name, notify: exits.append(notify)
    )
    bl.start_thread(Profile(name="p"), lambda m: None)
    # The first browser is gone but its exit callback has not run yet.
    bl._active_sessions.clear()
    bl._stop_notifiers.clear()
    bl.start_thread(Profile(name="p"), lambda m: None)

    exits[0]()

    assert bl.is_running("p")
    assert bl.spawned == ["p", "p"]


def test_api_launch_answers_409_when_the_browser_appeared_meanwhile(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from src.api.app import create_app
    from src.core.container import Container

    monkeypatch.chdir(tmp_path)
    # Keep the profile in tmp_path, not the per-user data dir (config
    # defaults are absolute since the data-loss fix).
    import src.services.profile.manager as mgr_mod

    monkeypatch.setattr(mgr_mod, "DATA_DIR", str(tmp_path / "camoufox_data"))
    monkeypatch.setattr(mgr_mod, "PROFILES_FILE", str(tmp_path / "profiles.json"))
    import src.core.container as container_mod

    monkeypatch.setattr(container_mod, "LOG_DIR", str(tmp_path / "logs"))
    container = Container()
    client = TestClient(create_app(container), base_url="http://127.0.0.1")
    assert client.post("/api/v1/profiles", json={"name": "p"}).status_code in (200, 201)
    monkeypatch.setattr(container.browser_launcher, "is_running", lambda name: False)
    monkeypatch.setattr(container.browser_launcher, "start_thread", lambda *a, **k: False)

    r = client.post("/api/v1/browser/p/launch")

    assert r.status_code == 409
    assert r.json()["detail"] == "Browser already running"
