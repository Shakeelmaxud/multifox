"""Request/response schemas for the fingerprint leak test."""

from __future__ import annotations

from pydantic import BaseModel, Field


class LeakTestRequest(BaseModel):
    site: str = Field(
        "pixelscan",
        description="Leak-test site key; see GET /browser/{name}/leaktest/sites",
    )
    load_timeout_s: int = Field(
        90, ge=10, le=300, description="Seconds to wait for the site to load"
    )
    settle_timeout_s: int = Field(
        60,
        ge=0,
        le=300,
        description="Seconds to wait for the site's checks to finish; 0 skips the check",
    )
    include_screenshot: bool = Field(
        True, description="Capture a screenshot of the site's own result"
    )


class LeakTestSignal(BaseModel):
    label: str = Field(description="Human-readable name of the value")
    value: str = Field(
        description=(
            "The site's own text, verbatim — or 'unreadable' when no result "
            "element could be found (see reason)"
        )
    )
    source: str | None = Field(default=None, description="CSS selector the value was read from")
    reason: str | None = Field(default=None, description="Why the value is unreadable, when it is")


class LeakTestResponse(BaseModel):
    profile: str
    site: str
    site_name: str
    site_url: str
    status: str = Field(
        description="'ok' when everything was read; 'partial' when anything "
        "was unreadable, unsettled or failed to capture — see warnings"
    )
    loaded: bool
    settled: bool
    settle_note: str | None
    page_url: str | None
    page_title: str | None
    raw_text: str = Field(description="The site's visible page text, verbatim — the result itself")
    raw_text_truncated: bool
    signals: dict[str, LeakTestSignal]
    screenshot_png_base64: str | None
    screenshot_error: str | None
    checked_at: str
    duration_s: float
    warnings: list[str]
