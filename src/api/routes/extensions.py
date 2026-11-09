"""Per-profile browser extensions: install, list, enable/disable, remove.

Install a ``.crx`` (Chrome engine) or ``.xpi`` (Camoufox/Firefox engine)
file on a profile. The file is validated and unpacked into the profile's
own directory; the extension loads the next time that profile's browser
launches — nothing is ever hot-patched into a running browser. Changing
an extension's enabled state or removing it while the browser runs is
refused (409); stop the browser first.

NOTE: this router is exported from ``src.api.routes`` as
``extensions_router`` but is not mounted yet — ``src/api/app.py`` needs
one line (the integration agent owns it)::

    app.include_router(extensions_router, prefix=API_PREFIX, dependencies=protected)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from ...core.logging import get_logger
from ...services.browser import preloaded as preloaded_service
from ...services.browser.extensions import (
    MAX_UPLOAD_BYTES,
    ExtensionError,
    ExtensionNotFoundError,
    install_extension,
    list_extensions,
    remove_extension,
    resolve_profile_dir,
    set_enabled,
)
from ...services.browser.preloaded import (
    PreloadedError,
    PreloadedFetchError,
    PreloadedNotFoundError,
)
from ..dependencies import get_browser_launcher, get_profile_manager
from ..helpers import require_profile
from ..schemas.common import ErrorResponse, SuccessResponse
from ..schemas.extensions import (
    ExtensionInstallResponse,
    ExtensionListResponse,
    ExtensionResponse,
    ExtensionToggleRequest,
    PreloadedExtensionResponse,
    PreloadedListResponse,
)

if TYPE_CHECKING:
    from ...interfaces import IBrowserLauncher, IProfileManager

logger = get_logger("api.extensions")

router = APIRouter(prefix="/profiles", tags=["extensions"])

_PM = Depends(get_profile_manager)
_BL = Depends(get_browser_launcher)


def _profile_dir(name: str, pm: IProfileManager):
    profile = require_profile(name, pm)
    return profile, resolve_profile_dir(profile.name)


def _responses(*codes: int) -> dict:
    return {c: {"model": ErrorResponse} for c in codes}


@router.get(
    "/{name}/extensions",
    response_model=ExtensionListResponse,
    responses=_responses(404),
)
def list_profile_extensions(
    name: str,
    pm: IProfileManager = _PM,
    bl: IBrowserLauncher = _BL,
) -> ExtensionListResponse:
    profile, profile_dir = _profile_dir(name, pm)
    try:
        records = list_extensions(profile_dir)
    except ExtensionError as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    return ExtensionListResponse(
        profile=profile.name,
        engine=profile.engine,
        extensions=[ExtensionResponse(**r.to_dict()) for r in records],
        browser_running=bl.is_running(name),
    )


@router.get(
    "/preloaded",
    response_model=PreloadedListResponse,
    responses=_responses(500),
)
def list_preloaded_extensions() -> PreloadedListResponse:
    """The vetted preloaded catalogue: bundled, download-on-demand and
    store-link-only entries. Nothing here is enabled by default."""
    try:
        entries = preloaded_service.list_preloaded()
    except PreloadedError as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
    return PreloadedListResponse(
        extensions=[PreloadedExtensionResponse(**e.to_dict()) for e in entries],
        total_bundled_bytes=sum(e.size_bytes or 0 for e in entries if e.bundled),
    )


@router.post(
    "/{name}/extensions/preloaded/{preloaded_id}",
    response_model=ExtensionInstallResponse,
    status_code=201,
    responses=_responses(400, 404, 502),
)
def install_preloaded_profile_extension(
    name: str,
    preloaded_id: str,
    pm: IProfileManager = _PM,
    bl: IBrowserLauncher = _BL,
) -> ExtensionInstallResponse:
    """Install a preloaded extension on a profile: from the shipped bundle,
    or fetched from its official store URL for download-on-demand entries.
    Store-link-only entries are refused (400) with the store URL in the
    detail. Like an upload, the extension loads on the next launch."""
    profile, profile_dir = _profile_dir(name, pm)
    try:
        record = preloaded_service.install_preloaded(
            profile_dir, preloaded_id, profile_engine=profile.engine
        )
    except PreloadedNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except PreloadedFetchError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    except PreloadedError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    running = bl.is_running(name)
    logger.info(
        "Installed preloaded extension %s (%s) on profile %s",
        record.name,
        record.id,
        profile.name,
    )
    return ExtensionInstallResponse(**record.to_dict(), applies_on_next_launch=running)


@router.post(
    "/{name}/extensions",
    response_model=ExtensionInstallResponse,
    status_code=201,
    responses=_responses(400, 404),
)
def install_profile_extension(
    name: str,
    file: UploadFile = File(...),
    pm: IProfileManager = _PM,
    bl: IBrowserLauncher = _BL,
) -> ExtensionInstallResponse:
    profile, profile_dir = _profile_dir(name, pm)
    # Sync read of the spooled file: the route is a plain def, like the
    # other routes. Cap the read so a huge upload cannot fill the disk.
    data = bytearray()
    while True:
        chunk = file.file.read(1024 * 256)
        if not chunk:
            break
        data += chunk
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=400, detail="Extension file is too large")
    try:
        record = install_extension(
            profile_dir,
            file.filename or "extension",
            bytes(data),
            engine=profile.engine,
        )
    except ExtensionError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    running = bl.is_running(name)
    logger.info(
        "Installed extension %s (%s) on profile %s",
        record.name,
        record.id,
        profile.name,
    )
    return ExtensionInstallResponse(**record.to_dict(), applies_on_next_launch=running)


@router.patch(
    "/{name}/extensions/{ext_id}",
    response_model=ExtensionResponse,
    responses=_responses(404, 409),
)
def toggle_profile_extension(
    name: str,
    ext_id: str,
    body: ExtensionToggleRequest,
    pm: IProfileManager = _PM,
    bl: IBrowserLauncher = _BL,
) -> ExtensionResponse:
    _, profile_dir = _profile_dir(name, pm)
    if bl.is_running(name):
        raise HTTPException(
            status_code=409,
            detail="Browser is running: stop it first, extensions apply at launch",
        )
    try:
        record = set_enabled(profile_dir, ext_id, body.enabled)
    except ExtensionNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return ExtensionResponse(**record.to_dict())


@router.delete(
    "/{name}/extensions/{ext_id}",
    response_model=SuccessResponse,
    responses=_responses(404, 409),
)
def delete_profile_extension(
    name: str,
    ext_id: str,
    pm: IProfileManager = _PM,
    bl: IBrowserLauncher = _BL,
) -> SuccessResponse:
    _, profile_dir = _profile_dir(name, pm)
    if bl.is_running(name):
        raise HTTPException(
            status_code=409,
            detail="Browser is running: stop it first, extensions apply at launch",
        )
    try:
        remove_extension(profile_dir, ext_id)
    except ExtensionNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    logger.info("Removed extension %s from profile %s", ext_id, name)
    return SuccessResponse(message="Extension removed")
