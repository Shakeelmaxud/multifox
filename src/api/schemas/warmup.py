from pydantic import BaseModel, Field, model_validator

from ...services.browser.warmup import WarmupConfig


class WarmupStartRequest(BaseModel):
    sites: list[str] | None = Field(
        default=None,
        description="Sites to visit; defaults to the built-in varied list",
    )
    max_sites: int | None = Field(
        default=None, ge=1, le=50, description="Cap on sites visited this run"
    )
    min_dwell_s: float = Field(default=8.0, ge=1, le=300, description="Shortest stay per site")
    max_dwell_s: float = Field(default=45.0, ge=1, le=600, description="Longest stay per site")
    min_scrolls: int = Field(default=2, ge=0, le=50)
    max_scrolls: int = Field(default=8, ge=0, le=50)
    scroll_pause_min_s: float = Field(
        default=1.0, ge=0, le=60, description="Shortest pause between scrolls"
    )
    scroll_pause_max_s: float = Field(
        default=4.0, ge=0, le=60, description="Longest pause between scrolls"
    )
    follow_link_chance: float = Field(
        default=0.35, ge=0, le=1, description="Chance of following an in-page link per site"
    )
    follow_link_dwell_min_s: float = Field(
        default=3.0, ge=0, le=120, description="Shortest extra dwell after following a link"
    )
    follow_link_dwell_max_s: float = Field(
        default=10.0, ge=0, le=120, description="Longest extra dwell after following a link"
    )
    mouse_move_chance: float = Field(
        default=0.5, ge=0, le=1, description="Chance of a mouse move per scroll step"
    )
    seed: int | None = Field(
        default=None, description="Fixed seed = reproducible site order and timings"
    )
    stop_browser_when_done: bool = Field(
        default=False, description="Stop the profile's browser when the run finishes"
    )

    @model_validator(mode="after")
    def _check_ranges(self) -> "WarmupStartRequest":
        if self.max_dwell_s < self.min_dwell_s:
            raise ValueError("max_dwell_s must be >= min_dwell_s")
        if self.max_scrolls < self.min_scrolls:
            raise ValueError("max_scrolls must be >= min_scrolls")
        if self.scroll_pause_max_s < self.scroll_pause_min_s:
            raise ValueError("scroll_pause_max_s must be >= scroll_pause_min_s")
        if self.follow_link_dwell_max_s < self.follow_link_dwell_min_s:
            raise ValueError("follow_link_dwell_max_s must be >= follow_link_dwell_min_s")
        if self.sites is not None and not self.sites:
            raise ValueError("sites must not be empty")
        return self

    def to_config(self) -> WarmupConfig:
        return WarmupConfig(
            sites=self.sites,
            max_sites=self.max_sites,
            min_dwell_s=self.min_dwell_s,
            max_dwell_s=self.max_dwell_s,
            min_scrolls=self.min_scrolls,
            max_scrolls=self.max_scrolls,
            scroll_pause_min_s=self.scroll_pause_min_s,
            scroll_pause_max_s=self.scroll_pause_max_s,
            follow_link_chance=self.follow_link_chance,
            follow_link_dwell_min_s=self.follow_link_dwell_min_s,
            follow_link_dwell_max_s=self.follow_link_dwell_max_s,
            mouse_move_chance=self.mouse_move_chance,
            seed=self.seed,
            stop_browser_when_done=self.stop_browser_when_done,
        )


class WarmupSiteResult(BaseModel):
    site: str
    status: str  # loaded | failed | stopped
    seconds: float
    scrolls: int
    followed_link: bool
    followed_url: str | None
    error: str | None


class WarmupStatusResponse(BaseModel):
    profile: str
    state: str  # running | done | stopped | failed
    started_at: float | None
    finished_at: float | None
    elapsed_s: float
    current_site: str | None
    sites_done: int
    sites_total: int
    results: list[WarmupSiteResult]
    error: str | None
