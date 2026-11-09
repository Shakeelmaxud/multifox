"""Refuse profile/secret API operations while the vault is locked.

When a vault exists and is locked, every ``/api/v1`` route except the
vault endpoints themselves (status/unlock/create/...) and the public
health/info endpoints answers ``423 Locked``. The web panel (``/``) and
its font assets stay reachable so the user can see the lock screen and
unlock. The vault routes enforce the lock themselves too (defense in
depth), so the secret endpoints stay safe even if this middleware is
ever bypassed.
"""

from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

_EXEMPT_PREFIXES = ("/api/v1/vault/", "/api/v1/vault")
# /mcp stays reachable: the MCP server is a thin client of this same REST
# API, so its profile tools still hit the 423 above on their inner calls.
_EXEMPT_PATHS = {"/api/v1/health", "/api/v1/info", "/", "/mcp"}


class VaultLockMiddleware:
    """ASGI middleware; installed unconditionally in ``create_app``.

    It is a no-op when no vault exists (the first-run / skipped-vault
    state) and when the vault is unlocked.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path in _EXEMPT_PATHS or path.startswith(_EXEMPT_PREFIXES):
            await self.app(scope, receive, send)
            return
        if path.startswith("/assets/"):
            await self.app(scope, receive, send)
            return
        # Imported here (not at module load) so tests can swap the
        # process-wide service before the first request.
        from .routes.vault import get_vault_service

        try:
            locked = get_vault_service().is_locked
        except Exception:  # noqa: BLE001 - a broken vault must not take the API down
            locked = False
        if locked and path.startswith("/api/v1"):
            await JSONResponse(
                {"detail": "Vault is locked — unlock it to use profiles and secrets"},
                status_code=423,
            )(scope, receive, send)
            return
        await self.app(scope, receive, send)
