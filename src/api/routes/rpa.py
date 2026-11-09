"""RPA (no-code automation) templates: manage them and run them.

A template is an ordered list of page steps (navigate, wait, click, type,
...). Running one executes the steps, in order, against a profile that is
already running — the profile is never auto-launched. The first failing
step stops the run; the run log reports every step's status, timing and,
for the failing step, the error.

NOTE: this router is mounted in ``src/api/app.py`` (``app.include_router(
rpa_router, prefix=API_PREFIX, dependencies=protected)``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException

from ...services.automation.runner import RunnerError, TemplateRunner, get_run, list_runs
from ...services.automation.templates import TemplateStore, TemplateValidationError
from ...services.browser.launcher import BrowserControlError
from ..dependencies import get_browser_launcher, get_profile_manager
from ..helpers import require_profile
from ..schemas.rpa import TemplateCreateRequest, TemplateRunRequest

if TYPE_CHECKING:
    from ...interfaces import IBrowserLauncher

router = APIRouter(prefix="/rpa", tags=["rpa"])

_PM = Depends(get_profile_manager)
_BL = Depends(get_browser_launcher)


def _store() -> TemplateStore:
    return TemplateStore()


def _runner(bl: IBrowserLauncher) -> TemplateRunner:
    return TemplateRunner(bl)


@router.get("/templates")
def list_templates() -> dict:
    """Every template: built-ins first, then user templates."""
    return {"templates": _store().list_templates()}


@router.get("/templates/{name}")
def get_template(name: str) -> dict:
    """One template with its full step list."""
    try:
        template = _store().get_template(name)
    except TemplateValidationError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if template is None:
        raise HTTPException(status_code=404, detail=f"Template '{name}' not found")
    return template


@router.post("/templates", status_code=201)
def create_template(body: TemplateCreateRequest) -> dict:
    """Create (or replace) a user template. Strict validation: 400 on any
    bad step type, unknown field, bad parameter or disallowed URL.
    Built-in names cannot be overwritten."""
    try:
        return _store().save_template(body.model_dump())
    except TemplateValidationError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.delete("/templates/{name}")
def delete_template(name: str) -> dict:
    """Delete a user template. Built-ins cannot be deleted."""
    try:
        deleted = _store().delete_template(name)
    except TemplateValidationError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Template '{name}' not found")
    return {"deleted": name}


@router.post("/templates/{name}/run")
def run_template(
    name: str,
    body: TemplateRunRequest,
    pm=_PM,
    bl=_BL,
) -> Any:
    """Run a template against a running profile.

    404 when the template or the profile does not exist, 409 when the
    profile is not running. A run that fails mid-way returns the run log
    with HTTP 422; a completed run returns it with 200.
    """
    profile = require_profile(body.profile, pm)
    try:
        template = _store().get_template(name)
    except TemplateValidationError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if template is None:
        raise HTTPException(status_code=404, detail=f"Template '{name}' not found")
    try:
        log = _runner(bl).run(template, profile.name)
    except RunnerError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except BrowserControlError as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    if log["status"] == "failed":
        raise HTTPException(status_code=422, detail=log)
    return log


@router.get("/runs")
def list_runs_endpoint() -> dict:
    """One-line summaries of past runs, newest first."""
    return {"runs": list_runs()}


@router.get("/runs/{run_id}")
def get_run_endpoint(run_id: str) -> dict:
    """The full log of one past run."""
    log = get_run(run_id)
    if log is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found")
    return log
