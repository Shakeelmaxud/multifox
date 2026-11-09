from .browser import router as browser_router
from .extensions import router as extensions_router
from .leaktest import router as leaktest_router
from .licence import router as licence_router
from .mcp_setup import router as mcp_setup_router
from .page import router as page_router
from .profiles import router as profiles_router
from .proxy import router as proxy_router
from .rpa import router as rpa_router
from .sync import router as sync_router
from .update import router as update_router
from .vault import router as vault_router
from .warmup import router as warmup_router

__all__ = [
    "browser_router",
    "extensions_router",
    "leaktest_router",
    "licence_router",
    "mcp_setup_router",
    "page_router",
    "profiles_router",
    "proxy_router",
    "rpa_router",
    "sync_router",
    "update_router",
    "vault_router",
    "warmup_router",
]
