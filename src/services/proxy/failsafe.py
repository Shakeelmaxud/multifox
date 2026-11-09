"""Proxy fail-safe: refuse to launch a profile whose proxy is dead.

Checked in :meth:`BrowserLauncher.start_thread` before any browser process
is spawned, so the desktop UI, the API launch route and warm-up all get the
same protection. A profile with no proxy skips the check entirely.

Rules:
- TCP connect to the proxy host:port with a short timeout. Refused, timed
  out, unresolvable or otherwise unreachable means the proxy is dead.
- When the proxy carries credentials, a second probe verifies the
  credentials are accepted: a tiny HTTP request through an HTTP(S) proxy
  (``407`` means auth failed) or the SOCKS5 username/password subnegotiation
  for a SOCKS5 proxy. SOCKS4 has no password authentication to verify, so
  the TCP connect is the whole check there.
- Error messages name the proxy as ``host:port`` ONLY. Credentials never
  appear in an exception message, a log line or an API response.
"""

from __future__ import annotations

import base64
import socket
from urllib.parse import urlparse

from ...core.strings import get_string
from ...utils.proxy_parser import parse_proxy

# Short on purpose: a launch must fail fast on a dead proxy, never hang.
FAILSAFE_TIMEOUT = 6.0

_PROBE_HOST = "example.com"


class ProxyUnavailableError(Exception):
    """The profile's proxy cannot be used; launching is refused."""


class ProxyDeadError(ProxyUnavailableError):
    """The proxy is unreachable (refused, timed out, unresolvable)."""


class ProxyAuthError(ProxyUnavailableError):
    """The proxy is reachable but rejected the stored credentials."""


def _display(cfg: dict) -> str:
    """``host:port`` from a parsed proxy config, without credentials."""
    parsed = urlparse(cfg["server"])
    host = parsed.hostname or ""
    if ":" in host:  # IPv6
        host = f"[{host}]"
    return f"{host}:{parsed.port}"


def _reason(exc: OSError) -> str:
    if isinstance(exc, socket.gaierror):
        return "host could not be resolved"
    if isinstance(exc, ConnectionRefusedError):
        return "connection refused"
    return exc.strerror or "connection failed"


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ProxyDeadError("proxy closed the connection without answering")
        data += chunk
    return data


def _check_http_auth(
    sock: socket.socket,
    username: str,
    password: str,
    display: str,
    timeout: float,
) -> None:
    """Send a tiny GET through an HTTP(S) proxy; 407 means auth failed."""
    credentials = base64.b64encode(f"{username}:{password}".encode("utf-8", "replace")).decode(
        "ascii"
    )
    request = (
        f"GET http://{_PROBE_HOST}/ HTTP/1.1\r\n"
        f"Host: {_PROBE_HOST}\r\n"
        f"Proxy-Authorization: Basic {credentials}\r\n"
        "Proxy-Connection: close\r\n"
        "Connection: close\r\n\r\n"
    )
    try:
        sock.sendall(request.encode("ascii"))
        data = sock.recv(4096)
    except TimeoutError:
        raise ProxyDeadError(
            get_string("proxy_failsafe_timeout", proxy=display, seconds=f"{timeout:g}")
        ) from None
    except OSError as e:
        raise ProxyDeadError(f"Proxy {display} is unreachable: {_reason(e)}") from e
    if not data:
        raise ProxyDeadError(f"Proxy {display} closed the connection without answering")
    try:
        status = int(data.split(b"\r\n", 1)[0].decode("iso-8859-1").split()[1])
    except (ValueError, IndexError):
        raise ProxyDeadError(f"Proxy {display} gave an unreadable response") from None
    if status == 407:
        raise ProxyAuthError(get_string("proxy_failsafe_auth_failed", proxy=display))
    # Any other status means the proxy answered with these credentials.


def _check_socks5_auth(
    sock: socket.socket,
    username: str,
    password: str,
    display: str,
    timeout: float,
) -> None:
    """SOCKS5 greeting + username/password subnegotiation (RFC 1928/1929)."""
    try:
        sock.sendall(b"\x05\x01\x02")  # version 5, 1 method: username/password
        method = _recv_exact(sock, 2)[1]
    except TimeoutError:
        raise ProxyDeadError(
            get_string("proxy_failsafe_timeout", proxy=display, seconds=f"{timeout:g}")
        ) from None
    except ProxyDeadError:
        raise
    except OSError as e:
        raise ProxyDeadError(f"Proxy {display} is unreachable: {_reason(e)}") from e
    if method == 0xFF:
        raise ProxyAuthError(
            f"Proxy authentication failed for {display}: "
            "the proxy accepts no authentication method."
        )
    if method == 0x00:
        return  # Proxy wants no auth; the credentials are simply unused.
    if method != 0x02:
        raise ProxyDeadError(f"Proxy {display} gave an unexpected SOCKS5 reply")
    user = username.encode("utf-8", "replace")
    pw = password.encode("utf-8", "replace")
    if len(user) > 255 or len(pw) > 255:
        raise ProxyAuthError(f"Proxy authentication failed for {display}: credentials too long")
    try:
        sock.sendall(b"\x01" + bytes([len(user)]) + user + bytes([len(pw)]) + pw)
        status = _recv_exact(sock, 2)[1]
    except TimeoutError:
        raise ProxyDeadError(
            get_string("proxy_failsafe_timeout", proxy=display, seconds=f"{timeout:g}")
        ) from None
    except ProxyDeadError:
        raise
    except OSError as e:
        raise ProxyDeadError(f"Proxy {display} is unreachable: {_reason(e)}") from e
    if status != 0x00:
        raise ProxyAuthError(
            f"Proxy authentication failed for {display}: "
            "the proxy rejected the username/password. "
            "Check the proxy credentials; the profile was not launched."
        )


def verify_proxy_before_launch(proxy: str | None, timeout: float = FAILSAFE_TIMEOUT) -> None:
    """Raise if `proxy` is dead or rejects its credentials; else return.

    No proxy (``None`` / blank / ``"None"``) returns immediately — the
    profile connects directly and no check runs. A malformed proxy string
    that cannot be parsed is treated as dead: launching with it could never
    work, and the raw string is never echoed (it may contain credentials).
    """
    if not proxy or not str(proxy).strip() or str(proxy).strip() == "None":
        return
    cfg = parse_proxy(str(proxy))
    if cfg is None:
        raise ProxyDeadError(get_string("proxy_failsafe_invalid"))
    display = _display(cfg)
    parsed = urlparse(cfg["server"])
    host, port = parsed.hostname or "", parsed.port
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except TimeoutError:
        raise ProxyDeadError(
            get_string("proxy_failsafe_timeout", proxy=display, seconds=f"{timeout:g}")
        ) from None
    except OSError as e:
        raise ProxyDeadError(
            get_string("proxy_failsafe_dead", proxy=display, reason=_reason(e))
        ) from e
    try:
        username = cfg.get("username")
        if not username:
            return  # No credentials: a live TCP connect is the whole check.
        sock.settimeout(timeout)
        scheme = parsed.scheme.lower()
        if scheme == "socks5":
            _check_socks5_auth(sock, username, cfg.get("password", ""), display, timeout)
        elif scheme in ("socks4", "socks4a"):
            # SOCKS4 has no password authentication to verify.
            return
        else:
            _check_http_auth(sock, username, cfg.get("password", ""), display, timeout)
    finally:
        sock.close()
