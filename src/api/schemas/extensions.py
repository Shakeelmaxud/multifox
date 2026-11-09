"""Schemas for per-profile browser extensions."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ExtensionResponse(BaseModel):
    id: str
    name: str
    version: str
    description: str = ""
    engine: str
    source_file: str
    enabled: bool
    signed: bool
    manifest_id: str | None = None
    manifest_version: int | None = None
    installed_at: str = ""


class ExtensionListResponse(BaseModel):
    profile: str
    engine: str
    extensions: list[ExtensionResponse]
    browser_running: bool = False


class ExtensionInstallResponse(ExtensionResponse):
    # True when the browser is running: the new extension only loads on the
    # next launch; nothing is hot-patched into the running browser.
    applies_on_next_launch: bool = False


class ExtensionToggleRequest(BaseModel):
    enabled: bool = Field(description="True to enable, False to disable")


class PreloadedExtensionResponse(BaseModel):
    """One entry from src/assets/preloaded-extensions/preloaded.json."""

    id: str
    name: str
    version: str
    engine: str
    description: str = ""
    permissions: list[str] = []
    licence: str
    source_url: str
    download_url: str | None = None
    bundled: bool
    fetchable: bool = False
    file: str | None = None
    sha256: str | None = None
    size_bytes: int | None = None
    default_enabled: bool = False


class PreloadedListResponse(BaseModel):
    extensions: list[PreloadedExtensionResponse]
    total_bundled_bytes: int = 0
