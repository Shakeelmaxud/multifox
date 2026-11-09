"""Licence API: status, activation, deactivation.

Routes
------
* ``GET  /licence/status``     — current tier, expiry, days left.
* ``POST /licence/activate``   — ``{"key": "MF1-..."}``; verifies the Ed25519
  signature locally, stores the licence, and checks in with the licence
  server when one is configured.
* ``POST /licence/deactivate`` — remove the stored licence (back to free).

WIRING (integration agent): this router is NOT yet registered in
``src/api/app.py`` on purpose — that file is owned by another feature.
Register it with::

    from .routes.licence import router as licence_router
    app.include_router(licence_router, prefix=API_PREFIX, dependencies=protected)

and add ``licence_router`` to ``src/api/routes/__init__.py``.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ...services.licence import FREE_PROFILE_LIMIT, LicenceService
from ..schemas.licence import (
    ActivateRequest,
    ActivateResponse,
    LicenceStatusResponse,
)

router = APIRouter(prefix="/licence", tags=["licence"])

_service: LicenceService | None = None


def get_licence_service() -> LicenceService:
    """Process-wide LicenceService (cheap: reads a small JSON file)."""
    global _service  # noqa: PLW0603 - intentional lazy singleton
    if _service is None:
        _service = LicenceService()
    return _service


def _status_response(service: LicenceService) -> LicenceStatusResponse:
    data = service.status()
    return LicenceStatusResponse(
        tier=data["tier"],
        status=data["status"],
        key_id=data["key_id"],
        customer=data["customer"],
        plan=data["plan"],
        expiry=data["expiry"],
        days_left=data["days_left"],
        last_verified_at=data["last_verified_at"],
        server_configured=data["server_configured"],
        server_status=data["server_status"],
        free_profile_limit=FREE_PROFILE_LIMIT,
    )


@router.get("/status", response_model=LicenceStatusResponse)
def licence_status() -> LicenceStatusResponse:
    return _status_response(get_licence_service())


@router.post("/activate", response_model=ActivateResponse)
def licence_activate(body: ActivateRequest) -> ActivateResponse:
    service = get_licence_service()
    result = service.activate(body.key.strip())
    if not result["ok"]:
        raise HTTPException(
            status_code=400,
            detail=f"licence activation failed: {result['error']}",
        )
    return ActivateResponse(
        success=True,
        error=None,
        server=result["server"],
        status=_status_response(service),
    )


@router.post("/deactivate", response_model=LicenceStatusResponse)
def licence_deactivate() -> LicenceStatusResponse:
    service = get_licence_service()
    service.deactivate()
    return _status_response(service)
