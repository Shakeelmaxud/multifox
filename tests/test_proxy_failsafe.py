"""Proxy fail-safe tests: dead proxy blocks launch, live proxy allows it.

No real network is used: a live proxy is a dummy TCP server on 127.0.0.1,
a dead proxy is a closed local port, and auth behaviour is faked by tiny
HTTP / SOCKS5 servers that speak just enough of the protocol.
"""

import contextlib
import socket
import threading
import time

import pytest

from src.models.profile import Profile
from src.services.browser import launcher as launcher_mod
from src.services.browser.launcher import BrowserLauncher
from src.services.proxy.failsafe import (
    ProxyAuthError,
    ProxyDeadError,
    verify_proxy_before_launch,
)

USER = "alice-secret-user"
PASSWORD = "s3cret-pw-123"


def _closed_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class _TCPServer:
    """Dummy TCP server on 127.0.0.1; `handler(conn)` runs per connection."""

    def __init__(self, handler):
        self._handler = handler
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(8)
        self._srv.settimeout(0.5)
        self.port = self._srv.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(5)
        self._srv.close()
        return False

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn, _ = self._srv.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        try:
            self._handler(conn)
        except OSError:
            pass
        finally:
            with contextlib.suppress(OSError):
                conn.close()


def _accept_only(conn):
    """A live proxy that accepts TCP and does nothing else."""
    conn.settimeout(2)
    with contextlib.suppress(OSError):
        conn.recv(4096)


def _silent(conn):
    """Accepts TCP and never answers: the auth probe must time out, not hang."""
    conn.settimeout(5)
    with contextlib.suppress(OSError):
        time.sleep(5)


def _http_proxy(status: int):
    def handler(conn):
        conn.settimeout(2)
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = conn.recv(4096)
            if not chunk:
                return
            data += chunk
        reason = {200: "OK", 407: "Proxy Authentication Required"}.get(status, "Status")
        conn.sendall(f"HTTP/1.1 {status} {reason}\r\nContent-Length: 0\r\n\r\n".encode("ascii"))

    return handler


def _read_exact(conn, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = conn.recv(size - len(data))
        if not chunk:
            raise OSError("connection closed")
        data += chunk
    return data


def _socks5_server(auth_status: int):
    def handler(conn):
        conn.settimeout(2)
        greeting = _read_exact(conn, 2)  # VER, NMETHODS
        _read_exact(conn, greeting[1])  # METHODS
        conn.sendall(b"\x05\x02")  # VER 5, METHOD username/password
        head = _read_exact(conn, 2)  # VER, ULEN
        _read_exact(conn, head[1])  # UNAME
        plen = _read_exact(conn, 1)[0]
        _read_exact(conn, plen)  # PASSWD
        conn.sendall(bytes([0x01, auth_status]))

    return handler


class FakeProc:
    def poll(self):
        return None


@pytest.fixture
def bl(monkeypatch):
    spawned = []

    def spawn(profile):
        spawned.append(profile.name)
        return FakeProc()

    monkeypatch.setattr(launcher_mod, "spawn_browser", spawn)
    monkeypatch.setattr(launcher_mod, "wait_for_exit", lambda *a: None)
    launcher = BrowserLauncher()
    monkeypatch.setattr(launcher, "_monitor_process", lambda *a: None)
    launcher.spawned = spawned
    yield launcher
    launcher._active_sessions.clear()


# --- the check itself -------------------------------------------------------


def test_no_proxy_skips_check_entirely(monkeypatch):
    def no_network(*a, **k):
        raise AssertionError("no socket should be opened without a proxy")

    monkeypatch.setattr(socket, "create_connection", no_network)
    verify_proxy_before_launch(None)
    verify_proxy_before_launch("")
    verify_proxy_before_launch("   ")
    verify_proxy_before_launch("None")


def test_dead_proxy_blocks_launch_and_names_proxy(bl):
    port = _closed_port()
    stopped = []
    profile = Profile(name="p", proxy=f"127.0.0.1:{port}")
    assert bl.start_thread(profile, lambda m: None, on_stop=lambda: stopped.append(1)) is True
    ok, error = bl.wait_for_launch("p", 5)
    assert ok is False
    assert error is not None
    assert f"127.0.0.1:{port}" in error
    assert bl.spawned == []  # no browser was ever spawned
    assert stopped == [1]


def test_dead_proxy_error_never_leaks_credentials():
    port = _closed_port()
    proxy = f"http://{USER}:{PASSWORD}@127.0.0.1:{port}"
    with pytest.raises(ProxyDeadError) as excinfo:
        verify_proxy_before_launch(proxy)
    assert f"127.0.0.1:{port}" in str(excinfo.value)
    assert USER not in str(excinfo.value)
    assert PASSWORD not in str(excinfo.value)
    assert "alice" not in str(excinfo.value)


def test_live_proxy_allows_launch(bl):
    with _TCPServer(_accept_only) as server:
        profile = Profile(name="p", proxy=f"127.0.0.1:{server.port}")
        assert bl.start_thread(profile, lambda m: None) is True
        assert bl.spawned == ["p"]
        assert bl.is_running("p")


def test_live_proxy_with_good_http_auth_allows_launch():
    with _TCPServer(_http_proxy(200)) as server:
        proxy = f"http://{USER}:{PASSWORD}@127.0.0.1:{server.port}"
        verify_proxy_before_launch(proxy)  # must not raise


def test_http_proxy_407_is_a_distinct_auth_error():
    with _TCPServer(_http_proxy(407)) as server:
        proxy = f"http://{USER}:{PASSWORD}@127.0.0.1:{server.port}"
        with pytest.raises(ProxyAuthError) as excinfo:
            verify_proxy_before_launch(proxy)
    assert "authentication failed" in str(excinfo.value).lower()
    assert f"127.0.0.1:{server.port}" in str(excinfo.value)
    assert USER not in str(excinfo.value)
    assert PASSWORD not in str(excinfo.value)


def test_auth_failed_proxy_blocks_launch_with_auth_message(bl):
    with _TCPServer(_http_proxy(407)) as server:
        proxy = f"http://{USER}:{PASSWORD}@127.0.0.1:{server.port}"
        bl.start_thread(Profile(name="p", proxy=proxy), lambda m: None)
        ok, error = bl.wait_for_launch("p", 5)
    assert ok is False
    assert error is not None
    assert "authentication failed" in error.lower()
    assert bl.spawned == []


def test_socks5_auth_rejected_is_a_distinct_auth_error():
    with _TCPServer(_socks5_server(0x01)) as server:
        proxy = f"socks5://{USER}:{PASSWORD}@127.0.0.1:{server.port}"
        with pytest.raises(ProxyAuthError) as excinfo:
            verify_proxy_before_launch(proxy)
    assert "authentication failed" in str(excinfo.value).lower()
    assert USER not in str(excinfo.value)
    assert PASSWORD not in str(excinfo.value)


def test_socks5_auth_accepted_allows_launch():
    with _TCPServer(_socks5_server(0x00)) as server:
        proxy = f"socks5://{USER}:{PASSWORD}@127.0.0.1:{server.port}"
        verify_proxy_before_launch(proxy)  # must not raise


def test_unresponsive_proxy_times_out_instead_of_hanging():
    with _TCPServer(_silent) as server:
        proxy = f"http://{USER}:{PASSWORD}@127.0.0.1:{server.port}"
        started = time.monotonic()
        with pytest.raises(ProxyDeadError) as excinfo:
            verify_proxy_before_launch(proxy, timeout=0.3)
        elapsed = time.monotonic() - started
    assert "timed out" in str(excinfo.value).lower()
    assert elapsed < 5  # the short timeout bounds the wait; no hang


def test_unreachable_host_is_dead_not_a_hang():
    started = time.monotonic()
    with pytest.raises(ProxyDeadError):
        verify_proxy_before_launch("10.255.255.1:54321", timeout=0.5)
    assert time.monotonic() - started < 5


def test_invalid_proxy_format_is_dead_and_leaks_nothing():
    with pytest.raises(ProxyDeadError) as excinfo:
        verify_proxy_before_launch("http://user:pass@")
    assert "user" not in str(excinfo.value)
    assert "pass" not in str(excinfo.value)


def test_provider_format_host_port_user_pass_is_checked():
    port = _closed_port()
    with pytest.raises(ProxyDeadError) as excinfo:
        verify_proxy_before_launch(f"127.0.0.1:{port}:{USER}:{PASSWORD}")
    assert f"127.0.0.1:{port}" in str(excinfo.value)
    assert USER not in str(excinfo.value)
    assert PASSWORD not in str(excinfo.value)


# --- the API surfaces the dead-proxy error ----------------------------------


def test_api_launch_reports_dead_proxy_error(tmp_path, monkeypatch):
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
    port = _closed_port()
    created = client.post("/api/v1/profiles", json={"name": "p", "proxy": f"127.0.0.1:{port}"})
    assert created.status_code in (200, 201)

    r = client.post("/api/v1/browser/p/launch")

    assert r.status_code == 502
    body = r.json()
    assert body["success"] is False
    assert f"127.0.0.1:{port}" in body["message"]
