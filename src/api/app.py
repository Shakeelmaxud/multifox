from __future__ import annotations

import contextlib
import pathlib
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse

from ..core.config import API_PORT, API_TOKEN, APP_VERSION, HEADLESS
from ..core.logging import get_logger
from . import mcp_http
from .auth import require_token
from .guard import LocalOnlyGuard
from .routes import (
    browser_router,
    extensions_router,
    leaktest_router,
    licence_router,
    mcp_setup_router,
    page_router,
    profiles_router,
    proxy_router,
    rpa_router,
    sync_router,
    update_router,
    vault_router,
    warmup_router,
)
from .schemas.common import SuccessResponse
from .vault_lock import VaultLockMiddleware

if TYPE_CHECKING:
    from ..core.container import Container

logger = get_logger("api")

API_PREFIX = "/api/v1"
VERSION = APP_VERSION
_PANEL = pathlib.Path(__file__).resolve().parents[1] / "web" / "index.html"
_FONTS = pathlib.Path(__file__).resolve().parents[1] / "assets" / "fonts"
# Served to the panel without a token: it needs them before login.
_FONT_FILES = {f.name: f for f in _FONTS.glob("*.ttf")}


def create_app(container: Container, self_url: str | None = None) -> FastAPI:
    """Build the FastAPI application.

    `self_url` is where this process's own API is reachable over loopback; the
    MCP endpoint's tools call back into it.
    """
    mcp_route, mcp_lifespan = mcp_http.build(
        self_url or f"http://127.0.0.1:{API_PORT}",
        API_TOKEN,
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # Licence client startup (licensing-server/DEPLOY.md §11): the
        # throttled server check-in + the anonymous daily ping run in a
        # background thread (never block startup, never raise), and the
        # heartbeat loop runs while the app is alive. This covers both
        # entry points — main.py starts this API server before the GUI,
        # and server mode runs this lifespan too — so no UI wiring is
        # needed. The loop is per-service idempotent: a second start is a
        # no-op, and the ping is throttled to once a day in the store.
        licence = container.licence_service
        licence.run_startup_tasks_async()
        licence.start_heartbeat()
        try:
            async with mcp_lifespan:
                yield
        finally:
            licence.stop_heartbeat()

    app = FastAPI(
        lifespan=lifespan,
        title="MultiFox API",
        description=(
            "REST API for MultiFox (Camoufox profile manager). When "
            "MULTIFOX_API_TOKEN is set, send it as `Authorization: Bearer <token>`."
        ),
        version=VERSION,
    )
    app.state.container = container
    if not API_TOKEN:
        # Token-less means local-only: block CSRF and DNS rebinding from websites.
        app.add_middleware(LocalOnlyGuard)
    # While a vault exists and is locked, every profile/secret operation
    # answers 423 except the vault endpoints themselves (see vault_lock).
    app.add_middleware(VaultLockMiddleware)

    protected = [Depends(require_token)]
    # extensions_router BEFORE profiles_router: FastAPI matches in
    # registration order, and the literal GET /profiles/preloaded must win
    # over the profiles router's GET /profiles/{name} (otherwise "preloaded"
    # is read as a profile name and returns 404).
    app.include_router(extensions_router, prefix=API_PREFIX, dependencies=protected)
    app.include_router(profiles_router, prefix=API_PREFIX, dependencies=protected)
    app.include_router(browser_router, prefix=API_PREFIX, dependencies=protected)
    app.include_router(page_router, prefix=API_PREFIX, dependencies=protected)
    app.include_router(proxy_router, prefix=API_PREFIX, dependencies=protected)
    app.include_router(mcp_setup_router, prefix=API_PREFIX, dependencies=protected)
    app.include_router(leaktest_router, prefix=API_PREFIX, dependencies=protected)
    app.include_router(warmup_router, prefix=API_PREFIX, dependencies=protected)
    app.include_router(sync_router, prefix=API_PREFIX, dependencies=protected)
    app.include_router(rpa_router, prefix=API_PREFIX, dependencies=protected)
    app.include_router(licence_router, prefix=API_PREFIX, dependencies=protected)
    app.include_router(update_router, prefix=API_PREFIX, dependencies=protected)
    app.include_router(vault_router, prefix=API_PREFIX, dependencies=protected)
    app.router.routes.append(mcp_route)

    @app.get(f"{API_PREFIX}/health", response_model=SuccessResponse, tags=["health"])
    def health_check() -> SuccessResponse:
        return SuccessResponse(message="MultiFox API is running")

    @app.get(f"{API_PREFIX}/info", tags=["health"])
    def info() -> dict:
        """Public, secret-free facts the web panel needs before logging in."""
        return {
            "name": "MultiFox",
            "version": VERSION,
            "auth_required": bool(API_TOKEN),
            "headless": HEADLESS,
            "mcp_path": mcp_http.MCP_PATH,
        }

    @app.get("/", include_in_schema=False)
    def panel() -> FileResponse:
        return FileResponse(_PANEL, headers={"Cache-Control": "no-store"})

    @app.get("/assets/fonts/{name}", include_in_schema=False)
    def font(name: str) -> FileResponse:
        path = _FONT_FILES.get(name)
        if path is None:
            raise HTTPException(status_code=404)
        return FileResponse(
            path, media_type="font/ttf", headers={"Cache-Control": "public, max-age=604800"}
        )

    logger.info("FastAPI application created")
    return app
