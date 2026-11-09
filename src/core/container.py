import logging
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING

from ..interfaces.protocols import IBrowserLauncher, IProfileManager, IProxyService
from .config import LOG_DIR, LOG_LEVEL
from .events import EventBus
from .logging import setup_logging

if TYPE_CHECKING:
    from ..services.browser.warmup import WarmupService
    from ..services.licence import LicenceService
    from ..services.update import UpdateService
    from ..services.vault import VaultService


class Container:
    def __init__(self) -> None:
        setup_logging(LOG_DIR, getattr(logging, LOG_LEVEL, logging.INFO))
        self._instances: dict = {}
        # The first API requests arrive on several worker threads at once; each
        # service must be built exactly once or they would hold separate state.
        self._lock = threading.RLock()

    def _get(self, key: str, build: Callable[[], object]):
        instance = self._instances.get(key)
        if instance is None:
            with self._lock:
                instance = self._instances.get(key)
                if instance is None:
                    instance = self._instances[key] = build()
        return instance

    @property
    def event_bus(self) -> EventBus:
        return self._get("eb", EventBus)

    @property
    def profile_manager(self) -> IProfileManager:
        from ..services.profile.manager import ProfileManager

        return self._get(
            "pm",
            lambda: ProfileManager(
                licence_service=self.licence_service,
                vault_service=self.vault_service,
            ),
        )

    @property
    def vault_service(self) -> "VaultService":
        from ..services.vault import VaultService

        return self._get("vault", VaultService.shared)

    @property
    def licence_service(self) -> "LicenceService":
        from ..services.licence import LicenceService

        return self._get("lic", LicenceService)

    @property
    def browser_launcher(self) -> IBrowserLauncher:
        from ..services.browser.launcher import BrowserLauncher

        return self._get("bl", lambda: BrowserLauncher(vault_service=self.vault_service))

    @property
    def proxy_service(self) -> IProxyService:
        from ..services.proxy.service import ProxyService

        return self._get("ps", ProxyService)

    @property
    def warmup_service(self) -> "WarmupService":
        from ..services.browser.warmup import WarmupService

        return self._get("wu", lambda: WarmupService(self.browser_launcher))

    @property
    def update_service(self) -> "UpdateService":
        from ..services.update import UpdateService

        return self._get("upd", UpdateService)
