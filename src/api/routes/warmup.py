"""Warm-up / cookie robot: human-like automated browsing for a profile.

Runs in the background (202 immediately); poll GET .../status for progress.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException

from ...core.logging import get_logger
from ...services.browser.warmup import WarmupAlreadyRunningError
from ..dependencies import get_profile_manager, get_warmup_service
from ..helpers import require_profile
from ..schemas.common import ErrorResponse
from ..schemas.warmup import WarmupStartRequest, WarmupStatusResponse

if TYPE_CHECKING:
    from ...interfaces import IProfileManager
    from ...services.browser.warmup import WarmupService

logger = get_logger("api.warmup")

router = APIRouter(prefix="/browser/{name}/warmup", tags=["warmup"])

_PM = Depends(get_profile_manager)
_WU = Depends(get_warmup_service)


@router.post(
    "/start",
    response_model=WarmupStatusResponse,
    status_code=202,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
)
def start_warmup(
    name: str,
    body: WarmupStartRequest,
    pm: IProfileManager = _PM,
    warmup: WarmupService = _WU,
) -> dict:
    """Start a warm-up run (launches the browser first when it is stopped).

    Returns the run status immediately; the run continues in the background.
    """
    profile = require_profile(name, pm)
    try:
        status = warmup.start(profile, body.to_config())
    except WarmupAlreadyRunningError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    logger.info("API started warm-up for: %s", name)
    return status


@router.post(
    "/stop",
    response_model=WarmupStatusResponse,
    responses={404: {"model": ErrorResponse}},
)
def stop_warmup(
    name: str,
    pm: IProfileManager = _PM,
    warmup: WarmupService = _WU,
) -> dict:
    """Ask a running warm-up to stop; returns the latest status."""
    require_profile(name, pm)
    status = warmup.stop(name)
    if status is None:
        raise HTTPException(status_code=404, detail=f"No warm-up run for profile '{name}'")
    logger.info("API stopped warm-up for: %s", name)
    return status


@router.get(
    "/status",
    response_model=WarmupStatusResponse,
    responses={404: {"model": ErrorResponse}},
)
def warmup_status(
    name: str,
    pm: IProfileManager = _PM,
    warmup: WarmupService = _WU,
) -> dict:
    """Progress of the profile's warm-up run (current site, sites done, results)."""
    require_profile(name, pm)
    status = warmup.status(name)
    if status is None:
        raise HTTPException(status_code=404, detail=f"No warm-up run for profile '{name}'")
    return status
