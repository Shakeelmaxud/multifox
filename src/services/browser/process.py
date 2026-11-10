import contextlib
import os
import pathlib
import signal
import subprocess
import sys
from collections.abc import Callable

from ...core.logging import get_logger
from ...models.profile import Profile
from . import display

logger = get_logger("browser.process")


_PROJECT_ROOT = str(pathlib.Path(__file__).parents[3])


def kill_process_tree(pid: int) -> None:
    """Kill a process and ALL its descendants. Best-effort, never raises.

    The browser is not the runner's direct child: the runner spawns
    Playwright's driver, which spawns chrome/firefox. Killing only the
    runner (Popen.terminate/kill) orphans the browser — it keeps running
    with the profile's data dir locked, and the next launch opens a
    duplicate window inside it. Always tree-kill a runner.
    """
    try:
        if os.name == "nt":
            # /T kills the whole tree rooted at pid (runner + driver +
            # browser). The app itself is the runner's parent, never a
            # descendant, so it is never touched.
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                timeout=15,
            )
        else:
            _kill_posix_tree(pid)
    except Exception:
        logger.debug("tree-kill failed for pid %s", pid, exc_info=True)


def _kill_posix_tree(pid: int) -> None:
    """SIGKILL pid and every descendant, children first (ps walk)."""
    try:
        out = subprocess.run(
            ["ps", "-eo", "pid=,ppid="],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except Exception:
        return
    children: dict[int, list[int]] = {}
    for line in out.stdout.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        try:
            child, parent = int(parts[0]), int(parts[1])
        except ValueError:
            continue
        children.setdefault(parent, []).append(child)
    order: list[int] = []
    stack = [pid]
    while stack:
        current = stack.pop()
        order.append(current)
        stack.extend(children.get(current, []))
    for p in reversed(order):  # children first, root last
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.kill(p, signal.SIGKILL)


def _matches_profile_dir(cmdline: str, profile_dir: str) -> bool:
    """True when a process command line runs a browser on this profile dir.

    The dir appears as e.g. --user-data-dir=<dir> (Chrome) or
    --profile <dir> (Firefox). The character after the dir must be a
    quote, whitespace or end-of-string, so a sibling profile "Shakeel2"
    never matches a scan for "Shakeel". Case-insensitive: Windows
    paths are, and profile names are case-insensitively unique.
    """
    variants = {
        profile_dir,
        profile_dir.replace(os.sep, "/"),
        profile_dir.replace("/", os.sep),
    }
    lowered = cmdline.lower()
    for variant in variants:
        needle = variant.lower()
        start = 0
        while True:
            i = lowered.find(needle, start)
            if i < 0:
                break
            after = i + len(needle)
            if after >= len(lowered) or lowered[after] in ('"', "'", " ", "\t"):
                return True
            start = i + 1
    return False


def find_browser_pids(profile_dir: str) -> list[int]:
    """PIDs of browser processes running on this profile's data dir.

    A browser that outlived its runner (orphaned Chrome/Firefox from a
    crashed or killed runner, or from another app process) still owns
    the profile, so launching again would open a duplicate window in
    it. The launcher uses this to treat such a profile as running.
    Best-effort: any error returns [] (launch proceeds; the
    _active_sessions / _busy guards still apply).
    """
    profile_dir = os.path.abspath(profile_dir)
    try:
        if os.name == "nt":
            return _find_browser_pids_windows(profile_dir)
        return _find_browser_pids_posix(profile_dir)
    except Exception:
        logger.debug("browser scan failed for %s", profile_dir, exc_info=True)
        return []


def _find_browser_pids_windows(profile_dir: str) -> list[int]:
    # The dir is passed via env var, not interpolated into the script,
    # so paths with spaces or quotes cannot break the quoting.
    script = (
        "Get-CimInstance Win32_Process | "
        "Where-Object { $_.CommandLine -and "
        "($_.CommandLine.ToLower().Contains($env:MF_SCAN_DIR.ToLower()) -or "
        "$_.CommandLine.ToLower().Contains($env:MF_SCAN_DIR2.ToLower())) } | "
        'ForEach-Object { "$($_.ProcessId)|$($_.CommandLine)" }'
    )
    env = dict(os.environ)
    env["MF_SCAN_DIR"] = profile_dir
    env["MF_SCAN_DIR2"] = profile_dir.replace(os.sep, "/")
    out = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=20,
        env=env,
    )
    pids: list[int] = []
    for line in out.stdout.splitlines():
        pid_s, _, cmdline = line.partition("|")
        try:
            pid = int(pid_s)
        except ValueError:
            continue
        if pid != os.getpid() and _matches_profile_dir(cmdline, profile_dir):
            pids.append(pid)
    return pids


def _find_browser_pids_posix(profile_dir: str) -> list[int]:
    # -ww: unlimited output width. Without it ps truncates command lines
    # (80 columns under pytest), cutting off the profile dir at the end
    # of the line and the scan finds nothing.
    out = subprocess.run(
        ["ps", "-eo", "pid=,args=", "-ww"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    pids: list[int] = []
    for line in out.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        if pid != os.getpid() and _matches_profile_dir(parts[1], profile_dir):
            pids.append(pid)
    return pids


def runner_command(profile: Profile) -> list[str]:
    """The runner for the profile's engine; both speak the same stdout protocol."""
    if profile.engine == "chrome":
        runner = ["-m", "chrome_engine.runner"]
    else:
        runner = [os.path.join(pathlib.Path(__file__).parent, "runner.py")]
    return [
        sys.executable,
        *runner,
        profile.name,
        str(profile.proxy),
        profile.os_type,
        profile.timezone or "",
        profile.locale or "",
    ]


def spawn_browser(profile: Profile) -> subprocess.Popen:
    """Spawn the browser subprocess for the given profile."""
    env = os.environ.copy()
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = _PROJECT_ROOT + (
        os.pathsep + existing_pythonpath if existing_pythonpath else ""
    )
    return subprocess.Popen(
        runner_command(profile),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        cwd=pathlib.Path.cwd(),
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )


def terminate(proc: subprocess.Popen, name: str, timeout: int = 5) -> None:
    """Gracefully terminate a browser process, force-kill on timeout.

    The force-kill is a TREE kill: proc.kill() alone orphans the
    browser (Playwright's driver + chrome survive a dead runner), and
    the orphan keeps the profile locked so the next launch opens a
    duplicate window inside it.
    """
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
            logger.info("Browser %s terminated gracefully", name)
        except subprocess.TimeoutExpired:
            kill_process_tree(proc.pid)
            with contextlib.suppress(Exception):
                proc.wait(timeout=5)
            logger.warning("Browser %s force killed (process tree) after timeout", name)
    except Exception as e:
        logger.exception("Error terminating browser %s: %s", name, e)
    finally:
        cleanup(proc)


def cleanup(proc: subprocess.Popen) -> None:
    """Stop the Xvfb of a runner that exited without stopping it (killed, crashed)."""
    if proc.poll() is not None:
        display.stop_for_runner(proc.pid)


def wait_for_exit(
    proc: subprocess.Popen,
    name: str,
    notify_stopped: Callable[[], None],
) -> None:
    """Block until the process exits, then fire the callback."""
    try:
        proc.wait()
    except Exception as e:
        logger.exception("Wait error for profile %s: %s", name, e)
    finally:
        # A runner that died on its own (crash, OOM kill) never ran its cleanup.
        cleanup(proc)
        notify_stopped()
