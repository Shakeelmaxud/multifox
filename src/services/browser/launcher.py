import atexit
import contextlib
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from typing import Any

from ...core.config import DATA_DIR
from ...core.logging import get_logger
from ...core.strings import get_string
from ...models.profile import Profile
from ..proxy.failsafe import verify_proxy_before_launch
from .control import TOKEN_HEADER
from .process import (
    find_browser_pids,
    kill_process_tree,
    spawn_browser,
    terminate,
    wait_for_exit,
)

logger = get_logger("browser.launcher")

_NOISY_PREFIXES = (
    "- [pid=",
    "console.error:",
    "Crash Annotation",
    "JavaScript error:",
    "WARNING: At least one completion condition",
)


class _LaunchResult:
    """Outcome of one launch, settled once the browser is ready or has failed."""

    def __init__(self) -> None:
        self.settled = threading.Event()
        self.ok = False
        self.error: str | None = None
        self._lock = threading.Lock()

    def settle(self, ok: bool, error: str | None = None) -> None:
        with self._lock:
            if self.settled.is_set():
                return
            self.ok = ok
            self.error = error
            self.settled.set()


class ProfileBusyError(Exception):
    """The profile's browser is running or another operation holds its data dir."""


class BrowserControlError(Exception):
    """A page action failed or the profile has no controllable browser."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


class BrowserLauncher:
    def __init__(self, vault_service=None) -> None:
        self._lock = threading.Lock()
        self._active_sessions: dict[str, subprocess.Popen] = {}
        self._stop_notifiers: dict[str, threading.Event] = {}
        self._launch_results: dict[str, _LaunchResult] = {}
        self._busy: set[str] = set()
        self._controls: dict[str, tuple[int, str]] = {}
        # Orphan-scan cache for the display path (is_running): enumerating
        # processes shells out (~0.3-1s on Windows), and the UI calls
        # is_running per row on every refresh. Decision points (launch /
        # stop / exclusive) always scan fresh — a duplicate must never
        # hinge on a stale verdict.
        self._orphan_cache: dict[str, tuple[float, bool]] = {}
        self._orphan_ttl = 5.0
        # Vault: when attached, the launch-time proxy is resolved here —
        # credentials stored in the vault are re-assembled onto the
        # profile's scheme://host:port, and a launch that needs vault
        # credentials while locked is refused before any browser spawns.
        self._vault_service = vault_service
        atexit.register(self.shutdown_all)

    @property
    def vault_service(self):
        return self._vault_service

    @vault_service.setter
    def vault_service(self, service) -> None:
        self._vault_service = service

    def _profile_data_dir(self, profile_name: str) -> str:
        return os.path.abspath(os.path.join(DATA_DIR, profile_name))

    def has_orphaned_browser(self, profile_name: str, *, fresh: bool = False) -> bool:
        """True when a browser process still owns this profile's data dir
        even though no runner session tracks it — an orphaned Chrome /
        Firefox from a crashed or killed runner, or from another app
        process that still has the browser open. Launching again would
        open a duplicate window inside that browser, so it counts as
        running.

        `fresh=True` scans right now (launch / stop / exclusive — the
        duplicate decision must be exact). Otherwise a cached verdict
        up to _orphan_ttl old is reused (display path).
        """
        if not fresh:
            hit = self._orphan_cache.get(profile_name)
            if hit is not None and time.monotonic() - hit[0] < self._orphan_ttl:
                return hit[1]
        alive = bool(find_browser_pids(self._profile_data_dir(profile_name)))
        self._orphan_cache[profile_name] = (time.monotonic(), alive)
        return alive

    @contextlib.contextmanager
    def exclusive(self, profile_name: str) -> Iterator[None]:
        """Hold a stopped profile's data dir; launches are refused meanwhile."""
        with self._lock:
            if profile_name in self._busy:
                raise ProfileBusyError(profile_name)
            proc = self._active_sessions.get(profile_name)
            if proc is not None and proc.poll() is None:
                raise ProfileBusyError(profile_name)
            self._busy.add(profile_name)
        try:
            # A browser orphaned by a dead runner still owns the data dir.
            if self.has_orphaned_browser(profile_name, fresh=True):
                raise ProfileBusyError(profile_name)
            yield
        finally:
            with self._lock:
                self._busy.discard(profile_name)

    def wait_for_launch(self, profile_name: str, timeout: float) -> tuple[bool, str | None]:
        """Block until the latest launch of a profile is ready or has failed.

        Returns (ok, error). A launch still pending after `timeout` reports
        (False, "timeout") while the browser keeps starting in the background.
        """
        with self._lock:
            result = self._launch_results.get(profile_name)
        if result is None:
            return False, "No launch in progress"
        if not result.settled.wait(timeout):
            return False, "timeout"
        return result.ok, result.error

    def shutdown_all(self) -> None:
        with self._lock:
            for name, proc in list(self._active_sessions.items()):
                notifier = self._stop_notifiers.pop(name, None)
                if notifier:
                    notifier.set()
                terminate(proc, name)
            self._active_sessions.clear()
        logger.info("All browser sessions terminated")

    def start_thread(
        self,
        profile: Profile,
        log_callback: Callable[[str], None],
        on_start: Callable[[], None] | None = None,
        on_ready: Callable[[], None] | None = None,
        on_stop: Callable[[], None] | None = None,
    ) -> bool:
        """Launch a profile's browser in the background.

        Returns False, without calling any callback, when the profile already
        has a browser. Otherwise returns True and later calls on_ready or
        on_stop, also when spawning fails. Raises ProfileBusyError while
        another launch or a stopped-profile operation holds the profile.
        """
        with self._lock:
            proc = self._active_sessions.get(profile.name)
            if proc is not None:
                if proc.poll() is None:
                    return False
                # Stale entry: the runner died. Drop it — but an orphaned
                # browser is checked below before any new spawn.
                del self._active_sessions[profile.name]
                self._stop_notifiers.pop(profile.name, None)
                self._controls.pop(profile.name, None)
            if profile.name in self._busy:
                raise ProfileBusyError(profile.name)
            # Reserve the profile until the process is registered, so two
            # concurrent launches cannot both spawn a browser.
            self._busy.add(profile.name)

        # A browser orphaned by a dead runner (or by another app process)
        # still owns this profile: launching again would open a duplicate
        # window inside it, so refuse — the caller reports "already
        # running" instead of spawning. The scan is fresh (never cached)
        # and runs outside the lock (it shells out); the _busy
        # reservation above blocks any concurrent launch meanwhile.
        if self.has_orphaned_browser(profile.name, fresh=True):
            with self._lock:
                self._busy.discard(profile.name)
            log_callback(get_string("browser_orphaned", name=profile.name))
            logger.warning(
                "Launch refused for profile %s: browser already running (orphaned)",
                profile.name,
            )
            return False

        stop_event = threading.Event()
        notify_lock = threading.Lock()
        result = _LaunchResult()

        def notify_stopped() -> None:
            with notify_lock:
                if stop_event.is_set():
                    return
                stop_event.set()
                result.settle(False, "Browser exited before it was ready")
                with self._lock:
                    # A newer launch may already own this name; leave it alone.
                    if self._stop_notifiers.get(profile.name) is stop_event:
                        self._controls.pop(profile.name, None)
                        self._active_sessions.pop(profile.name, None)
                        self._stop_notifiers.pop(profile.name, None)
                log_callback(get_string("session_ended", name=profile.name))
                logger.info(f"Session ended for profile: {profile.name}")
                if on_stop:
                    on_stop()

        registered = False
        try:
            with self._lock:
                self._launch_results[profile.name] = result
            log_callback(get_string("starting_profile", name=profile.name, os=profile.os_type))
            logger.info(f"Starting browser for profile: {profile.name}")
            if on_start:
                on_start()

            try:
                # Vault: resolve the launch-time proxy first. While the
                # vault is locked and this profile's credentials live in
                # it, resolve_profile_for_launch raises VaultLockedError,
                # caught below like any spawn failure — no browser spawns
                # and wait_for_launch() reports the locked-vault message.
                launch_profile = profile
                if self._vault_service is not None:
                    launch_profile = self._vault_service.resolve_profile_for_launch(profile)
                # Proxy fail-safe: a dead proxy (or one that rejects its
                # credentials) blocks the launch here, before any browser is
                # spawned. The exception is caught below like any spawn
                # failure, so wait_for_launch() — and the API launch route —
                # report the dead-proxy message to the caller.
                verify_proxy_before_launch(launch_profile.proxy)
                proc = spawn_browser(launch_profile)
                with self._lock:
                    self._active_sessions[profile.name] = proc
                    self._stop_notifiers[profile.name] = stop_event
                    self._busy.discard(profile.name)
                    registered = True

                threading.Thread(
                    target=self._monitor_process,
                    args=(proc, profile.name, log_callback, on_ready, notify_stopped, result),
                    daemon=True,
                ).start()
                threading.Thread(
                    target=wait_for_exit,
                    args=(proc, profile.name, notify_stopped),
                    daemon=True,
                ).start()
            except Exception as e:
                logger.exception(f"Error starting browser for {profile.name}: {e}")
                result.settle(False, str(e))
                with self._lock:
                    self._busy.discard(profile.name)
                log_callback(get_string("error_starting", error=e))
                if on_stop:
                    on_stop()
        finally:
            # Never keep the reservation when a callback raised before the
            # process was registered; the profile would stay busy for good.
            if not registered:
                with self._lock:
                    self._busy.discard(profile.name)
        return True

    def stop_profile(self, profile_name: str, timeout: int = 2) -> bool:
        with self._lock:
            proc = self._active_sessions.pop(profile_name, None)
            notifier = self._stop_notifiers.pop(profile_name, None)
            self._controls.pop(profile_name, None)
        if proc is not None:
            if notifier:
                notifier.set()
            terminate(proc, profile_name, timeout)
            logger.info("Stopped browser for profile: %s", profile_name)
            self._stop_sync_sessions(profile_name)
            return True
        # No runner session: an orphaned browser may still own the
        # profile (runner died, app restarted). Stop it by PID so the
        # user is never stuck with a browser they cannot close.
        pids = find_browser_pids(self._profile_data_dir(profile_name))
        if not pids:
            return False
        for pid in pids:
            kill_process_tree(pid)
        self._orphan_cache.pop(profile_name, None)
        logger.info(
            "Stopped orphaned browser for profile: %s (pids %s)",
            profile_name,
            pids,
        )
        self._stop_sync_sessions(profile_name)
        return True

    def _stop_sync_sessions(self, profile_name: str) -> None:
        # A sync session mirrors the source profile's input: with the source
        # gone there is nothing to mirror, so the session ends here — this
        # covers stops from the desktop app, the API and warm-up cleanup.
        # Local import: the synchronizer only needs the launcher protocol,
        # and the launcher must not import it at module load.
        try:
            from .synchronizer import get_sync_manager

            manager = get_sync_manager()
            for session in manager.list_sessions():
                if session.active and session.source == profile_name:
                    manager.stop_session(session.id)
                    logger.info(
                        "Stopped sync session %s (source %s stopped)",
                        session.id,
                        profile_name,
                    )
        except Exception as e:  # noqa: BLE001 - never fail a stop over sync
            logger.warning("Could not stop sync sessions for %s: %s", profile_name, e)

    def control(
        self,
        profile_name: str,
        action: str,
        params: dict[str, Any] | None = None,
        timeout: float = 60,
    ) -> Any:
        """Run a page action in a running profile's browser and return its result."""
        with self._lock:
            endpoint = self._controls.get(profile_name)
        if not self.is_running(profile_name):
            raise BrowserControlError("Browser is not running", status=409)
        if endpoint is None:
            # Process is up but has not announced its control channel yet.
            raise BrowserControlError("Browser is still starting", status=503)
        port, token = endpoint
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/action",
            data=json.dumps({"action": action, "params": params or {}}).encode(),
            headers={"Content-Type": "application/json", TOKEN_HEADER: token},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = json.loads(response.read())
        except urllib.error.HTTPError as e:
            body = json.loads(e.read() or b"{}")
            raise BrowserControlError(body.get("error", f"HTTP {e.code}"), status=e.code) from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise BrowserControlError(f"Browser did not respond: {e}", status=504) from e
        return body["result"]

    def running_profile_names(self) -> set[str]:
        with self._lock:
            stale = [n for n, p in self._active_sessions.items() if p.poll() is not None]
            for n in stale:
                self._active_sessions.pop(n, None)
                self._stop_notifiers.pop(n, None)
                self._controls.pop(n, None)
            return set(self._active_sessions.keys())

    def running_count(self) -> int:
        return len(self.running_profile_names())

    def is_running(self, profile_name: str) -> bool:
        with self._lock:
            proc = self._active_sessions.get(profile_name)
            if proc is not None:
                if proc.poll() is None:
                    return True
                del self._active_sessions[profile_name]
                self._stop_notifiers.pop(profile_name, None)
                self._controls.pop(profile_name, None)
                # The runner just died: any cached orphan verdict predates
                # it, so drop it — the check below must scan fresh.
                self._orphan_cache.pop(profile_name, None)
        # No live runner: a browser orphaned by a dead runner still
        # counts as running — the UI button, the API 409 guard and bulk
        # launch all read this, and launching again would open a
        # duplicate window inside the orphaned browser.
        return self.has_orphaned_browser(profile_name)

    def _monitor_process(
        self,
        proc: subprocess.Popen,
        name: str,
        log_callback: Callable[[str], None],
        on_ready: Callable[[], None] | None,
        notify_stopped: Callable[[], None],
        result: _LaunchResult,
    ) -> None:
        ready_notified = False
        try:
            if proc.stdout is None:
                return
            for line in iter(proc.stdout.readline, ""):
                msg = line.strip()
                if not msg:
                    continue
                if msg.startswith("CONTROL:"):
                    # Holds the control token: never log this line.
                    _, port, token = msg.split(":", 2)
                    with self._lock:
                        self._controls[name] = (int(port), token)
                    continue
                if msg == "BROWSER_STARTED":
                    result.settle(True)
                    if not ready_notified:
                        ready_notified = True
                        if on_ready:
                            on_ready()
                    log_callback(get_string("browser_started"))
                    logger.info("Browser started for profile: %s", name)
                    continue
                if msg == "BROWSER_CLOSED":
                    logger.info("Browser close detected for profile: %s", name)
                    notify_stopped()
                    terminate(proc, name, timeout=1)
                    continue
                if msg.startswith("LAUNCH_FAILED:") or msg == "LAUNCH_CANCELLED":
                    result.settle(False, msg.removeprefix("LAUNCH_FAILED:").strip())
                    log_callback(f"[{name}] {msg}")
                    logger.warning("Launch failed for profile %s: %s", name, msg)
                    notify_stopped()
                    terminate(proc, name, timeout=1)
                    break
                if msg.startswith(_NOISY_PREFIXES):
                    logger.debug("[%s] %s", name, msg)
                    continue
                if len(msg) > 400:
                    msg = msg[:400] + "..."
                log_callback(f"[{name}] {msg}")
                logger.debug("[%s] %s", name, msg)
        except Exception as e:
            logger.exception("Monitor error for profile %s: %s", name, e)
            log_callback(f"[{name}] Monitor error: {e}")
        finally:
            if proc.stdout is not None:
                with contextlib.suppress(Exception):
                    proc.stdout.close()
