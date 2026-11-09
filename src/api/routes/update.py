"""Signed auto-update API: status, manual check, download, install.

Routes
------
* ``GET  /update/status``   — current version, available version, state.
* ``POST /update/check``    — fetch + verify the release manifest now.
* ``POST /update/download`` — download + SHA-256-verify + stage the installer.
* ``POST /update/install``  — user-confirmed restart: launch the staged
  installer and report back; the caller quits the app right after so the
  installer can replace the files. In dev/source mode this is an explicit
  no-op (``installed: false``) — it never pretends an install happened.

The licence system is NOT involved here: licence rules change server-side
instantly without an app update, and update checks never call the licence
server. Offline check-ins are silent by design (state ``offline``, the
desktop app shows no popup on launch).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ...services.update import UpdateError, UpdateService
from ..dependencies import get_update_service
from ..schemas.common import SuccessResponse
from ..schemas.update import UpdateInstallResponse, UpdateStatusResponse

router = APIRouter(prefix="/update", tags=["update"])


def _status_response(service: UpdateService) -> UpdateStatusResponse:
    return UpdateStatusResponse(**service.status())


@router.get("/status", response_model=UpdateStatusResponse)
def update_status(service: UpdateService = Depends(get_update_service)) -> UpdateStatusResponse:
    return _status_response(service)


@router.post("/check", response_model=UpdateStatusResponse)
def update_check(service: UpdateService = Depends(get_update_service)) -> UpdateStatusResponse:
    # check() never raises for network/manifest problems: offline and bad
    # manifests are states (offline/error), not exceptions.
    service.check()
    return _status_response(service)


@router.post("/download", response_model=UpdateStatusResponse)
def update_download(
    service: UpdateService = Depends(get_update_service),
) -> UpdateStatusResponse:
    try:
        service.download()
    except UpdateError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return _status_response(service)


@router.post("/install", response_model=UpdateInstallResponse)
def update_install(
    service: UpdateService = Depends(get_update_service),
) -> UpdateInstallResponse:
    try:
        result = service.prepare_install()
    except UpdateError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return UpdateInstallResponse(**result)


@router.post("/check-async", response_model=SuccessResponse)
def update_check_async(
    service: UpdateService = Depends(get_update_service),
) -> SuccessResponse:
    """Start a background check (what the desktop app does on launch)."""
    service.check_async()
    return SuccessResponse(message="Update check started in the background")
