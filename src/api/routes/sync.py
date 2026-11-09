"""Synchronizer sessions: mirror one running profile's input to others.

A session replays mouse/keyboard events captured on a SOURCE profile to
every TARGET profile, human-like (random per-window delays, stepped mouse
moves, variable typing speed). Events are queued and replayed by a
background worker, so POST /event returns as soon as the event is queued.

NOTE: this router is exported from ``src.api.routes`` but must still be
mounted in ``src.api.app`` (one line: ``app.include_router(sync_router,
prefix=API_PREFIX, dependencies=protected)``) by the integration step.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from ...services.browser.synchronizer import SyncError, get_sync_manager
from ..dependencies import get_browser_launcher, get_profile_manager
from ..helpers import require_profile
from ..schemas.sync import SyncEventRequest, SyncStartRequest

router = APIRouter(prefix="/sync", tags=["sync"])

_PM = Depends(get_profile_manager)
_BL = Depends(get_browser_launcher)


@router.post("", status_code=201)
def start_session(body: SyncStartRequest, pm=_PM, bl=_BL) -> dict:
    """Start a sync session: source profile mirrored to 1+ target profiles."""
    require_profile(body.source, pm)
    for name in body.targets:
        require_profile(name, pm)
    try:
        session = get_sync_manager().start_session(body.source, body.targets, bl)
    except SyncError as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    return session.status()


@router.get("")
def list_sessions() -> dict:
    """All sync sessions (active and stopped), newest last."""
    return {"sessions": [s.status() for s in get_sync_manager().list_sessions()]}


@router.get("/{session_id}")
def session_status(session_id: str) -> dict:
    """Status of one session: source, targets, events replayed, per-target errors."""
    try:
        return get_sync_manager().get_session(session_id).status()
    except SyncError as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e


@router.delete("/{session_id}")
def stop_session(session_id: str) -> dict:
    """Stop a sync session cleanly."""
    try:
        return get_sync_manager().stop_session(session_id).status()
    except SyncError as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e


@router.post("/{session_id}/event", status_code=202)
def send_event(session_id: str, body: SyncEventRequest) -> dict[str, Any]:
    """Queue one input event for replay to every target of the session.

    Returns immediately; replay happens in the background with human-like
    per-window timing. Check GET /{session_id} for replay counts/errors.
    """
    try:
        event = get_sync_manager().enqueue_event(session_id, body.type, body.params)
    except SyncError as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    return {"accepted": True, "event_id": event["id"], "type": event["type"]}
