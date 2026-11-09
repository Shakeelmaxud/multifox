"""LicenceService: activation, tier status, free-tier limit, server check-in.

Tiers
-----
* ``free`` — no key: at most :data:`FREE_PROFILE_LIMIT` profiles.
* ``pro`` — a valid, unexpired, non-revoked key: unlimited profiles.
* ``locked`` — the server reported the key duplicated (used on another
  install) or revoked: premium features blocked, free-tier limit applies.
* ``expired`` — the key's expiry date has passed: free tier until renewed.
* ``grace_expired`` — the licence server is configured but has been
  unreachable for longer than :data:`OFFLINE_GRACE_DAYS`: free tier until
  a check-in succeeds again. A temporary network failure NEVER hard-locks
  a paying customer; only a long outage degrades the tier.

Server check-in
---------------
When ``MULTIFOX_LICENCE_URL`` is set (see ``src/core/config.py``), the app
checks in with the licence server on activation, on app start, and every
``checkin_interval_hours`` (default 6h). Each check-in sends ONLY
``{key, install_id_hash}`` — ``key`` is the key_id UUID from the licence
payload, never the full ``MF1-...`` string; no profile data, no personal
data. The server is the Node.js service in
``~/workspace/foxprofile-build/licensing-server/`` (own MySQL database
``licensing_db``, one table ``licenses``). It binds ``key`` to the first
install hash it sees; a different hash for the same key means the key is
shared, and the server answers ``duplicated`` — the app then locks to the
free tier. An unregistered key answers ``unknown`` and the app keeps
working on its local signature (the offline-grace clock keeps running
for it, so it degrades to free after 7 days unless the owner registers
it).

With no server URL configured, only the local Ed25519 signature and the
payload expiry are enforced, and the offline-grace rule does not apply
(there is no server to be unreachable from).

Anonymous ping + heartbeat (licensing-server/DEPLOY.md §11)
-----------------------------------------------------------
* Free installs send an anonymous ``POST /v1/ping`` with ONLY
  ``{install_id_hash, app_version, os}`` — no key, no profile data, no
  personal data — at most once per 24h (see :meth:`LicenceService.ping`).
* While the app runs, a daemon thread sends ``POST /v1/heartbeat`` every
  5 minutes with the same minimal payload plus ``key`` (the key_id UUID)
  ONLY when a licence is stored (see :meth:`LicenceService.start_heartbeat`).
  Both are fire-and-forget: every failure is swallowed silently and
  neither ever touches licence state, tier, or UI.
* ``activate()``/``check_in()`` also send the optional ``app_version``
  and ``os`` fields alongside ``key``/``install_id_hash`` (server records
  them when present, ignores them when absent).
"""

from __future__ import annotations

import contextlib
import json
import platform
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone

from ...core.config import APP_VERSION, LICENCE_URL
from .keys import (
    ExpiredKeyError,
    InvalidKeyError,
    days_left,
    verify_key,
)
from .store import LicenceStore

FREE_PROFILE_LIMIT = 5
CHECKIN_INTERVAL_HOURS = 6
OFFLINE_GRACE_DAYS = 7
HTTP_TIMEOUT_SECONDS = 10
# Anonymous ping: at most once per day (DEPLOY.md §11a).
PING_INTERVAL_HOURS = 24
# Heartbeat: "app is running" signal while the app runs (DEPLOY.md §11b).
HEARTBEAT_INTERVAL_SECONDS = 300

# Server-side statuses (see ~/workspace/foxprofile-build/licensing-server/).
# "unknown" = key never registered on the server (not in its enum for
# registered keys, but the honest answer for an unregistered one).
SERVER_ACTIVE = "active"
SERVER_DUPLICATED = "duplicated"
SERVER_REVOKED = "revoked"
SERVER_EXPIRED = "expired"
SERVER_UNKNOWN = "unknown"

# Local statuses stored in licence.json.
STATUS_PRO = "pro"
STATUS_LOCKED = "locked"
STATUS_EXPIRED = "expired"
STATUS_GRACE_EXPIRED = "grace_expired"

# check_in()/activate() report dicts use these "server" values.
SERVER_DISABLED = "disabled"
SERVER_UNREACHABLE = "unreachable"

HttpPost = Callable[[str, dict, int], dict]


def _os_string() -> str:
    """Short OS label for ping/heartbeat/check-in, e.g. ``"Windows 11"``.

    Server caps ``os`` at 64 chars; no machine name, username, or MAC —
    just the OS name + release.
    """
    system = platform.system() or "unknown"
    release = platform.release() or ""
    label = f"{system} {release}".strip()
    return label[:64] or "unknown"


def _default_http_post(url: str, payload: dict, timeout: int) -> dict:
    """POST JSON with urllib (stdlib only) and return the parsed JSON dict."""
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError, TimeoutError) as exc:
        raise ConnectionError(f"licence server request failed: {exc}") from exc


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


class LicenceService:
    """Owns licence state for one install. Construct once per process."""

    def __init__(
        self,
        store: LicenceStore | None = None,
        public_key_b64: str | None = None,
        server_url: str | None = None,
        checkin_interval_hours: int = CHECKIN_INTERVAL_HOURS,
        grace_days: int = OFFLINE_GRACE_DAYS,
        http_post: HttpPost | None = None,
    ) -> None:
        self._store = store or LicenceStore()
        self._public_key_b64 = public_key_b64  # None -> keys.PUBLIC_KEY_B64
        self._server_url = (LICENCE_URL if server_url is None else server_url).rstrip("/")
        self._checkin_interval = timedelta(hours=checkin_interval_hours)
        self._grace = timedelta(days=grace_days)
        self._http_post = http_post or _default_http_post
        self._ping_interval = timedelta(hours=PING_INTERVAL_HOURS)
        self._ping_lock = threading.Lock()
        self._heartbeat_lock = threading.Lock()
        self._heartbeat_thread: threading.Thread | None = None
        self._heartbeat_stop: threading.Event | None = None

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def _now(now: datetime | None) -> datetime:
        current = now or datetime.now(timezone.utc)
        return current if current.tzinfo else current.replace(tzinfo=timezone.utc)

    def _checkin_payload(self, state: dict) -> dict:
        # ONLY these fields ever leave the machine. No profile data,
        # no personal data, and the raw install id is never sent.
        # "key" is the key_id UUID from the licence payload, NOT the full
        # MF1-... key string (see licensing-server/DEPLOY.md).
        # app_version/os are OPTIONAL (DEPLOY.md §11c): the server records
        # them when present and ignores them when absent, so old app
        # versions keep working unchanged.
        return {
            "key": state["key_id"],
            "install_id_hash": self._store.install_id_hash(),
            "app_version": APP_VERSION[:32],
            "os": _os_string(),
        }

    def _anonymous_payload(self) -> dict:
        """The minimal payload for ping/heartbeat: no key, no personal data."""
        return {
            "install_id_hash": self._store.install_id_hash(),
            "app_version": APP_VERSION[:32],
            "os": _os_string(),
        }

    def _heartbeat_payload(self) -> dict:
        """Anonymous payload plus ``key`` (key_id UUID) ONLY when licensed."""
        payload = self._anonymous_payload()
        state = self._store.load_state()
        if state and state.get("key_id"):
            payload["key"] = state["key_id"]
        return payload

    def _server_post(self, path: str, state: dict) -> dict:
        return self._http_post(
            f"{self._server_url}{path}",
            self._checkin_payload(state),
            HTTP_TIMEOUT_SECONDS,
        )

    # -- status ----------------------------------------------------------
    def status(self, now: datetime | None = None) -> dict:
        """Current licence status. Never raises for a missing/corrupt store."""
        current = self._now(now)
        today = current.date()
        state = self._store.load_state()
        base = {
            "tier": "free",
            "status": "free",
            "key_id": None,
            "customer": None,
            "plan": None,
            "expiry": None,
            "days_left": None,
            "last_verified_at": None,
            "server_configured": bool(self._server_url),
            "server_status": None,
        }
        if not state:
            return base
        base.update(
            {
                "key_id": state.get("key_id"),
                "customer": state.get("customer"),
                "plan": state.get("plan"),
                "expiry": state.get("expiry"),
                "last_verified_at": state.get("last_verified_at"),
                "server_status": state.get("server_status"),
            }
        )
        try:
            expiry = date.fromisoformat(state["expiry"])
        except (KeyError, TypeError, ValueError):
            return base
        base["days_left"] = (expiry - today).days
        # Expired: once an expired key is observed, latch the state into the
        # store so the free tier is enforced until the key is renewed (a new
        # activation overwrites the state). Without the latch, a later call
        # with an earlier ``now`` would report the key as pro again even
        # though it was already seen expired.
        if expiry < today or state.get("status") == STATUS_EXPIRED:
            if state.get("status") != STATUS_EXPIRED:
                state["status"] = STATUS_EXPIRED
                self._store.save_state(state)
            base["status"] = "expired"
            return base
        if state.get("status") == STATUS_LOCKED or state.get("server_status") in (
            SERVER_DUPLICATED,
            SERVER_REVOKED,
        ):
            base["status"] = "locked"
            return base
        # A latched grace expiry sticks until a check-in succeeds again
        # (check_in resets the stored status to pro on SERVER_ACTIVE).
        if state.get("status") == STATUS_GRACE_EXPIRED:
            base["status"] = "grace_expired"
            return base
        if self._server_url:
            last_verified = _parse_dt(state.get("last_verified_at"))
            if last_verified is not None and current - last_verified > self._grace:
                if state.get("status") != STATUS_GRACE_EXPIRED:
                    state["status"] = STATUS_GRACE_EXPIRED
                    self._store.save_state(state)
                base["status"] = "grace_expired"
                return base
        base["tier"] = "pro"
        base["status"] = "pro"
        return base

    def is_pro(self, now: datetime | None = None) -> bool:
        return self.status(now)["tier"] == "pro"

    def can_create_profile(
        self, current_count: int, now: datetime | None = None
    ) -> tuple[bool, str]:
        """Enforce the free-tier limit.

        Returns ``(allowed, reason)``; ``reason`` is empty when allowed.
        The integration point is ``ProfileManager.add_profile`` (a later
        agent wires this call in — this module does not import it).
        ``now`` exists for testing; production callers omit it.
        """
        if self.is_pro(now):
            return True, ""
        if current_count < FREE_PROFILE_LIMIT:
            return True, ""
        return (
            False,
            f"Free tier allows up to {FREE_PROFILE_LIMIT} profiles. "
            "Activate a Pro licence key for unlimited profiles.",
        )

    # -- activation ------------------------------------------------------
    def activate(self, key: str, now: datetime | None = None) -> dict:
        """Verify a key locally, store it, and check in with the server.

        Returns ``{"ok": bool, "error": str | None, "server": str,
        "status": {...}}``. ``error`` is one of ``invalid_key``,
        ``expired_key``, ``duplicated``, ``revoked``. ``server`` is
        ``disabled`` (no URL configured), ``ok``, ``unreachable``, or the
        server-reported status. A failed/unreachable server never blocks a
        locally valid activation — the grace clock starts at activation.
        """
        current = self._now(now)
        try:
            payload = verify_key(
                key,
                **({"public_key_b64": self._public_key_b64} if self._public_key_b64 else {}),
                today=current.date(),
            )
        except ExpiredKeyError:
            return {
                "ok": False,
                "error": "expired_key",
                "server": SERVER_DISABLED,
                "status": self.status(current),
            }
        except InvalidKeyError:
            return {
                "ok": False,
                "error": "invalid_key",
                "server": SERVER_DISABLED,
                "status": self.status(current),
            }

        state = {
            "key_id": payload["key_id"],
            "customer": payload["customer"],
            "plan": payload["plan"],
            "expiry": payload["expiry"],
            "status": STATUS_PRO,
            "server_status": None,
            "last_verified_at": current.isoformat(),
            "last_checkin_at": None,
        }
        self._store.save_state(state)

        server = SERVER_DISABLED
        if self._server_url:
            try:
                response = self._server_post("/v1/activate", state)
            except ConnectionError:
                server = SERVER_UNREACHABLE
            else:
                server = str(response.get("status") or SERVER_UNKNOWN)
                state["server_status"] = server
                state["last_checkin_at"] = current.isoformat()
                if server in (SERVER_DUPLICATED, SERVER_REVOKED):
                    state["status"] = STATUS_LOCKED
                    self._store.save_state(state)
                    return {
                        "ok": False,
                        "error": server,
                        "server": server,
                        "status": self.status(current),
                    }
                if server == SERVER_EXPIRED:
                    state["status"] = STATUS_EXPIRED
                    self._store.save_state(state)
                    return {
                        "ok": False,
                        "error": "expired_key",
                        "server": server,
                        "status": self.status(current),
                    }
                if server == SERVER_ACTIVE:
                    state["last_verified_at"] = current.isoformat()
                self._store.save_state(state)
        return {"ok": True, "error": None, "server": server, "status": self.status(current)}

    def deactivate(self, now: datetime | None = None) -> dict:
        """Remove the stored licence and return to the free tier."""
        self._store.clear_state()
        return self.status(now)

    # -- periodic check-in -----------------------------------------------
    def check_in(self, now: datetime | None = None, force: bool = False) -> dict:
        """Check in with the licence server (throttled to the interval).

        Returns ``{"checked": bool, "reason": str, "server": str | None,
        "status": {...}}``. ``checked`` is False when there is nothing to
        check (no key, no server URL, interval not elapsed) or the server
        could not be reached — in the last case the previous state keeps
        working under the offline-grace rule.
        """
        current = self._now(now)
        state = self._store.load_state()
        if not state or not state.get("key_id"):
            return {
                "checked": False,
                "reason": "no_licence",
                "server": None,
                "status": self.status(current),
            }
        if not self._server_url:
            return {
                "checked": False,
                "reason": "server_disabled",
                "server": SERVER_DISABLED,
                "status": self.status(current),
            }
        if not force:
            last = _parse_dt(state.get("last_checkin_at"))
            if last is not None and current - last < self._checkin_interval:
                return {
                    "checked": False,
                    "reason": "too_soon",
                    "server": None,
                    "status": self.status(current),
                }
        try:
            response = self._server_post("/v1/check-in", state)
        except ConnectionError:
            return {
                "checked": False,
                "reason": "unreachable",
                "server": SERVER_UNREACHABLE,
                "status": self.status(current),
            }

        server = str(response.get("status") or SERVER_UNKNOWN)
        state["server_status"] = server
        state["last_checkin_at"] = current.isoformat()
        if server == SERVER_ACTIVE:
            state["status"] = STATUS_PRO
            state["last_verified_at"] = current.isoformat()
            if response.get("expiry"):
                state["expiry"] = response["expiry"]
        elif server in (SERVER_DUPLICATED, SERVER_REVOKED):
            state["status"] = STATUS_LOCKED
        elif server == SERVER_EXPIRED:
            state["status"] = STATUS_EXPIRED
        self._store.save_state(state)
        return {"checked": True, "reason": server, "server": server, "status": self.status(current)}

    def check_in_on_start(self, now: datetime | None = None) -> dict:
        """App-start check-in: same throttling as :meth:`check_in`."""
        return self.check_in(now=now, force=False)

    # -- anonymous ping ----------------------------------------------------
    def ping(self, now: datetime | None = None, force: bool = False) -> dict:
        """Anonymous free-install ping (``POST /v1/ping``), at most once a day.

        Sends ONLY ``{install_id_hash, app_version, os}`` — no key, no
        profile data, no personal data. Free installs only: a stored
        licence is covered by the heartbeat + check-in instead, so a
        licensed install is never also recorded as a free row.

        Fire-and-forget: never raises, never changes licence state, tier,
        or UI. A failed ping records nothing, so the next scheduled ping
        is the retry. Returns ``{"pinged": bool, "reason": str}`` where
        reason is ``ok`` | ``server_disabled`` | ``licensed`` | ``too_soon``
        | ``unreachable``.
        """
        current = self._now(now)
        if not self._server_url:
            return {"pinged": False, "reason": "server_disabled"}
        state = self._store.load_state()
        if state and state.get("key_id"):
            return {"pinged": False, "reason": "licensed"}
        with self._ping_lock:
            if not force:
                last = self._store.get_last_ping_at()
                if last is not None and current - last < self._ping_interval:
                    return {"pinged": False, "reason": "too_soon"}
            try:
                self._http_post(
                    f"{self._server_url}/v1/ping",
                    self._anonymous_payload(),
                    HTTP_TIMEOUT_SECONDS,
                )
            except Exception:
                # Swallowed silently by design (DEPLOY.md §11a): a failed
                # ping NEVER affects the app, the tier, or licence state.
                return {"pinged": False, "reason": "unreachable"}
            self._store.set_last_ping_at(current)
            return {"pinged": True, "reason": "ok"}

    def ping_async(self) -> None:
        """Run :meth:`ping` in a background daemon thread (app launch).

        Non-blocking: the UI/server never waits on the network. The ping
        itself is throttled to once a day, so a duplicate call is a no-op.
        """
        thread = threading.Thread(target=self.ping, name="multifox-licence-ping", daemon=True)
        thread.start()

    # -- heartbeat ---------------------------------------------------------
    def send_heartbeat(self) -> bool:
        """One ``POST /v1/heartbeat`` (``key`` only when licensed).

        Fire-and-forget: returns False (never raises) on any failure,
        including no server configured, and never touches licence state —
        the server only refreshes ``last_seen_at`` on heartbeat.
        """
        if not self._server_url:
            return False
        try:
            self._http_post(
                f"{self._server_url}/v1/heartbeat",
                self._heartbeat_payload(),
                HTTP_TIMEOUT_SECONDS,
            )
        except Exception:
            return False
        return True

    def start_heartbeat(self, interval_seconds: int = HEARTBEAT_INTERVAL_SECONDS) -> bool:
        """Start the background heartbeat loop (daemon thread).

        Sends one heartbeat immediately, then one every ``interval_seconds``
        (default 5 minutes). Idempotent: a second call while the loop is
        already running is a no-op and returns False; the first start
        returns True. ``interval_seconds`` exists for tests — production
        callers omit it.
        """
        with self._heartbeat_lock:
            if self._heartbeat_thread is not None and self._heartbeat_thread.is_alive():
                return False
            stop = threading.Event()
            self._heartbeat_stop = stop
            thread = threading.Thread(
                target=self._heartbeat_loop,
                args=(interval_seconds, stop),
                name="multifox-licence-heartbeat",
                daemon=True,
            )
            self._heartbeat_thread = thread
            thread.start()
            return True

    def stop_heartbeat(self) -> None:
        """Stop the heartbeat loop. Idempotent; safe to call twice or
        when no loop is running. Returns promptly (joins at most ~2s)."""
        with self._heartbeat_lock:
            stop = self._heartbeat_stop
            thread = self._heartbeat_thread
            self._heartbeat_thread = None
            self._heartbeat_stop = None
        if stop is not None:
            stop.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)

    def is_heartbeat_running(self) -> bool:
        """True while the heartbeat loop thread is alive."""
        thread = self._heartbeat_thread
        return thread is not None and thread.is_alive()

    def _heartbeat_loop(self, interval_seconds: int, stop: threading.Event) -> None:
        # Immediate first beat so the install shows "online now" promptly,
        # then one every interval. stop.wait() both sleeps and wakes early
        # on stop_heartbeat(); every error is already swallowed by
        # send_heartbeat(), so the loop itself cannot raise.
        while True:
            self.send_heartbeat()
            if stop.wait(timeout=interval_seconds):
                return

    def run_startup_tasks_async(self) -> None:
        """App-start licence work in a background daemon thread.

        Runs the throttled server check-in (licensed installs) and the
        anonymous ping (free installs), both fire-and-forget — neither
        blocks startup and neither raises.
        """

        def _run() -> None:
            with contextlib.suppress(Exception):
                self.check_in_on_start()
            self.ping()

        thread = threading.Thread(target=_run, name="multifox-licence-startup", daemon=True)
        thread.start()

    # -- introspection ---------------------------------------------------
    def days_left(self, now: datetime | None = None) -> int | None:
        """Days until the stored key expires (None when there is no key)."""
        state = self._store.load_state()
        if not state or not state.get("expiry"):
            return None
        try:
            return days_left({"expiry": state["expiry"]}, today=self._now(now).date())
        except ValueError:
            return None
