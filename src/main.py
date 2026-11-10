import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.api.app import create_app
from src.api.auth import check_bind_safety
from src.api.server import APIServer
from src.core.config import API_HOST, API_PORT, API_TOKEN
from src.core.container import Container
from src.core.logging import get_logger
from src.ui.app import App

logger = get_logger("main")


def _dispatch_frozen_subcommand(argv: list[str]) -> int | None:
    """Run a re-invoked subcommand in-process; None for a normal launch.

    The browser launcher and the cookie tool re-invoke sys.executable
    with the same arguments the source run uses (``-m
    chrome_engine.runner ...``, ``<path>/runner.py ...``,
    ``<path>/cookie_tool.py ...``). A frozen executable always runs
    main.py and ignores those arguments, so without this dispatch a
    frozen build would start a SECOND copy of the whole app instead of
    the browser runner — every profile launch failed that way. Dispatch
    here: run the subcommand and return its exit code. The path
    arguments are matched by suffix only, because in a frozen build the
    .py files do not exist on disk (only their modules do).
    """
    args = list(argv[1:])
    if not args:
        return None
    if args[0] == "-m" and len(args) >= 2 and args[1] == "chrome_engine.runner":
        from chrome_engine.runner import main as _chrome_main

        sys.argv = ["chrome_engine.runner", *args[2:]]
        return _chrome_main()
    if args[0].endswith("runner.py"):
        from src.services.browser.runner import main as _camoufox_main

        sys.argv = ["runner.py", *args[1:]]
        return _camoufox_main()
    if args[0].endswith("cookie_tool.py"):
        from src.services.browser.cookie_tool import main as _cookie_main

        sys.argv = ["cookie_tool.py", *args[1:]]
        return _cookie_main()
    return None


def main() -> None:
    code = _dispatch_frozen_subcommand(sys.argv)
    if code is not None:
        raise SystemExit(code)
    check_bind_safety(API_HOST, API_TOKEN)
    container = Container()

    fastapi_app = create_app(container)
    api_server = APIServer(fastapi_app)
    api_server.start()
    logger.info("API available at http://%s:%s/api/v1", API_HOST, API_PORT)

    try:
        gui = App(container)
        gui.run()
    finally:
        api_server.stop()


if __name__ == "__main__":
    main()
