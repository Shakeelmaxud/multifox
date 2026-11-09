from pydantic import BaseModel, Field, field_validator

from ...models.profile import normalize_tags


def _normalize_tags_value(v: list[str] | None) -> list[str] | None:
    """Normalize tags so the API stores them already stripped, lowercased and
    deduped; count/length limits are still enforced in the route (400 with a
    message) rather than failing schema validation."""
    if v is None:
        return None
    return normalize_tags(v)


class ProfileCreate(BaseModel):
    name: str
    proxy: str | None = None
    os_type: str = "windows"
    timezone: str | None = Field(
        None, description="IANA timezone, e.g. Asia/Ho_Chi_Minh. Unset = follow the IP"
    )
    locale: str | None = Field(
        None, description="language-REGION, e.g. vi-VN. Unset = follow the IP"
    )
    engine: str = Field(
        "camoufox",
        description="camoufox (Firefox) or chrome (Chromium, fingerprint-chromium). "
        "Fixed once the profile is created",
    )
    notes: str = Field(
        "",
        description="Free-text note about what the profile is for (max 2000 characters)",
    )
    tags: list[str] = Field(
        default_factory=list,
        description="Short labels to find the profile again; "
        "stripped, lowercased and deduped, max 10 tags of max 20 characters each",
    )

    @field_validator("tags", mode="before")
    @classmethod
    def _normalize_tags(cls, v: list[str] | None) -> list[str] | None:
        return _normalize_tags_value(v)


class ProfileUpdate(BaseModel):
    """All fields optional — only supplied fields are changed."""

    name: str | None = None
    proxy: str | None = None
    os_type: str | None = None
    timezone: str | None = Field(None, description='"" switches back to automatic')
    locale: str | None = Field(None, description='"" switches back to automatic')
    engine: str | None = Field(None, description="Cannot be changed; only the current value")
    notes: str | None = Field(
        None,
        description='Free-text note; "" clears it (max 2000 characters)',
    )
    tags: list[str] | None = Field(
        None,
        description="Replaces the tag list; [] clears it. Same normalization/limits as create",
    )

    @field_validator("tags", mode="before")
    @classmethod
    def _normalize_tags(cls, v: list[str] | None) -> list[str] | None:
        return _normalize_tags_value(v)


class ProfileResponse(BaseModel):
    name: str
    proxy: str | None
    os_type: str
    timezone: str | None = None
    locale: str | None = None
    engine: str = "camoufox"
    notes: str = ""
    tags: list[str] = Field(default_factory=list)
    data_dir: str
    is_running: bool


class ProfileListResponse(BaseModel):
    profiles: list[ProfileResponse]
    total: int


class DataDirResponse(BaseModel):
    name: str
    data_dir: str
    exists: bool


class ExportRequest(BaseModel):
    export_dir: str
    include_data: bool = True


class ExportResponse(BaseModel):
    success: bool
    zip_path: str | None = None
    error: str | None = None


class ImportRequest(BaseModel):
    zip_path: str
    overwrite: bool = False


class ImportResponse(BaseModel):
    success: bool
    profile_name: str | None = None
    error: str | None = None


class CookieImportRequest(BaseModel):
    """Cookies as JSON (Cookie-Editor / EditThisCookie / Playwright) or Netscape text."""

    content: str


class CookieImportResponse(BaseModel):
    success: bool
    imported: int = 0
    error: str | None = None


class FingerprintResponse(BaseModel):
    name: str
    exists: bool
    os: str | None = None
    platform: str | None = None
    screen: str | None = None
    hardware_concurrency: int | None = None
