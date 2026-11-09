from dataclasses import asdict, dataclass, field

# Browser engines a profile can run on. A profile keeps its engine for life:
# the two keep incompatible browser data in the same directory.
ENGINES = ("camoufox", "chrome")

# Notes/tags limits (feature: notes/tags per profile).
MAX_TAGS_PER_PROFILE = 10
MAX_TAG_LENGTH = 20
MAX_NOTES_LENGTH = 2000


def normalize_tags(tags: object) -> list[str]:
    """Normalize raw tags: strip whitespace, lowercase, drop empties and
    non-strings, dedupe keeping first occurrence order. No count/length
    enforcement here — that is validate_tags(); loading old data must never
    fail on it."""
    if not isinstance(tags, (list, tuple, set)):
        return []
    seen: set[str] = set()
    out: list[str] = []
    for raw in tags:
        if not isinstance(raw, str):
            continue
        tag = raw.strip().lower()
        if tag and tag not in seen:
            seen.add(tag)
            out.append(tag)
    return out


def validate_tags(tags: object) -> tuple[bool, str]:
    """Check normalized tags against the limits. Returns (ok, message)."""
    normalized = normalize_tags(tags)
    if len(normalized) > MAX_TAGS_PER_PROFILE:
        return False, f"At most {MAX_TAGS_PER_PROFILE} tags per profile"
    for tag in normalized:
        if len(tag) > MAX_TAG_LENGTH:
            return False, f"Tag too long (max {MAX_TAG_LENGTH} characters): {tag!r}"
    return True, ""


def validate_notes(notes: object) -> tuple[bool, str]:
    """Check a notes value. Returns (ok, message)."""
    if notes is None:
        return True, ""
    if not isinstance(notes, str):
        return False, "Notes must be text"
    if len(notes) > MAX_NOTES_LENGTH:
        return False, f"Notes too long (max {MAX_NOTES_LENGTH} characters)"
    return True, ""


@dataclass
class Profile:
    name: str
    proxy: str | None = None
    os_type: str = "windows"
    # None = follow the proxy's exit IP (Camoufox geoip); set to pin a value.
    timezone: str | None = None
    locale: str | None = None
    engine: str = "camoufox"
    # Free-text note about what the profile is for, and short labels used to
    # find it again. Both are optional and default to empty.
    notes: str = ""
    tags: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        # Keep stored data tidy no matter which path built the profile
        # (manager load, API, import): notes is always a string, tags are
        # always normalized. Limits are enforced at the write boundary
        # (manager add/update, API), not here, so old data always loads.
        self.notes = self.notes if isinstance(self.notes, str) else ""
        self.tags = normalize_tags(self.tags)

    def to_dict(self) -> dict:
        return asdict(self)
