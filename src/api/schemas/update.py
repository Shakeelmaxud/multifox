"""Schemas for the signed auto-update API."""

from __future__ import annotations

from pydantic import BaseModel, Field


class UpdateStatusResponse(BaseModel):
    current_version: str
    available_version: str | None = None
    # idle | checking | up_to_date | available | downloading | staged | offline | error
    state: str
    error: str | None = None
    last_checked_at: str | None = None
    staged_version: str | None = None
    staged_path: str | None = None
    packaged: bool = False
    manifest_url: str


class UpdateInstallResponse(BaseModel):
    installed: bool = Field(
        ...,
        description="True when the installer was launched (packaged app). "
        "False in dev/source mode: the install step is an explicit no-op.",
    )
    mode: str = Field(..., description="'packaged' or 'dev'")
    message: str
    version: str | None = None
    installer: str | None = None
