"""Pydantic schemas for the licence API (``src/api/routes/licence.py``)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ActivateRequest(BaseModel):
    key: str = Field(..., min_length=1, description="Licence key, 'MF1-...'.")


class LicenceStatusResponse(BaseModel):
    tier: str = Field(..., description="'free' or 'pro'")
    status: str = Field(
        ...,
        description="'free', 'pro', 'locked', 'expired' or 'grace_expired'",
    )
    key_id: str | None = None
    customer: str | None = None
    plan: str | None = None
    expiry: str | None = Field(None, description="ISO date, last valid day")
    days_left: int | None = None
    last_verified_at: str | None = None
    server_configured: bool = False
    server_status: str | None = None
    free_profile_limit: int = 5


class ActivateResponse(BaseModel):
    success: bool = True
    error: str | None = None
    server: str = Field(
        ...,
        description="'disabled', 'active', 'unreachable', or the server status",
    )
    status: LicenceStatusResponse
