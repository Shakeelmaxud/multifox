"""MultiFox licence system — Ed25519-signed keys, free tier of 5 profiles."""

from .keys import (
    ExpiredKeyError,
    InvalidKeyError,
    LicenceKeyError,
    generate_keypair,
    mint_key,
    verify_key,
)
from .service import (
    CHECKIN_INTERVAL_HOURS,
    FREE_PROFILE_LIMIT,
    HEARTBEAT_INTERVAL_SECONDS,
    OFFLINE_GRACE_DAYS,
    PING_INTERVAL_HOURS,
    LicenceService,
)
from .store import LicenceStore

__all__ = [
    "CHECKIN_INTERVAL_HOURS",
    "FREE_PROFILE_LIMIT",
    "HEARTBEAT_INTERVAL_SECONDS",
    "OFFLINE_GRACE_DAYS",
    "PING_INTERVAL_HOURS",
    "ExpiredKeyError",
    "InvalidKeyError",
    "LicenceKeyError",
    "LicenceService",
    "LicenceStore",
    "generate_keypair",
    "mint_key",
    "verify_key",
]
