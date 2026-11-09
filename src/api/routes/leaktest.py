"""Fingerprint leak test for a running profile.

Navigates the profile's active tab to a leak-test site (PixelScan, IPHey)
and returns what the site itself reports — verbatim page text, structured
signals read from the site's own result elements, and a screenshot. No
score or verdict is ever invented here; anything unreadable is reported
as "unreadable" with the reason.

NOTE: this router is mounted in ``src/api/app.py`` (``app.include_router(
leaktest_router, prefix=API_PREFIX, dependencies=protected)``).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ...services.browser.leaktest import LeakTestError, LeakTestService, list_sites
from ..dependencies import get_browser_launcher, get_profile_manager
from ..helpers import require_profile
from ..schemas.leaktest import LeakTestRequest, LeakTestResponse

router = APIRouter(prefix="/browser/{name}/leaktest", tags=["leaktest"])

_PM = Depends(get_profile_manager)
_BL = Depends(get_browser_launcher)


@router.get("/sites")
def list_leak_test_sites(name: str) -> dict:
    """Leak-test sites this build knows how to check.

    ``name`` is part of the path only; no profile lookup is done here.
    """
    return {"sites": list_sites()}


@router.post("", response_model=LeakTestResponse)
def run_leak_test(name: str, body: LeakTestRequest, pm=_PM, bl=_BL) -> dict:
    """Run the leak test in the running profile's active tab.

    404 when the profile does not exist, 409 when its browser is not
    running, 504 when the site does not finish loading in time.
    """
    require_profile(name, pm)
    try:
        return LeakTestService(bl).run(
            name,
            site=body.site,
            load_timeout_s=body.load_timeout_s,
            settle_timeout_s=body.settle_timeout_s,
            include_screenshot=body.include_screenshot,
        )
    except LeakTestError as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
