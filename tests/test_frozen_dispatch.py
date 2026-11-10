"""Frozen-exe subcommand dispatch (src/main.py).

The browser launcher and the cookie tool re-invoke sys.executable with
the same arguments the source run uses (``-m chrome_engine.runner``,
``<path>/runner.py``, ``<path>/cookie_tool.py``). A frozen exe always
runs main.py and ignores those arguments, so main.py dispatches them to
the runner/cookie-tool entry points instead of starting a second copy
of the whole app — without this, every profile launch in a frozen
build fails (the PyInstaller twin of the Nuitka "-m" deployment
error SHAKEEL hit on 2026-11-10).
"""

import subprocess
import sys
import types
from pathlib import Path

import pytest

from src.main import _dispatch_frozen_subcommand

REPO_ROOT = Path(__file__).parents[1]


@pytest.fixture(autouse=True)
def _restore_argv(monkeypatch):
    # The dispatch rewrites sys.argv for the subcommand; restore it.
    monkeypatch.setattr(sys, "argv", ["MultiFox.exe"])


@pytest.mark.parametrize(
    "argv",
    [[], ["MultiFox.exe"], ["MultiFox.exe", "--help"], ["MultiFox.exe", "something.py"]],
)
def test_dispatch_returns_none_for_normal_launch(argv):
    assert _dispatch_frozen_subcommand(argv) is None


def _stub_module(monkeypatch, name, code):
    """Register a fake module whose main() records sys.argv and returns code."""
    seen = {}

    class _Fake:
        @staticmethod
        def main():
            seen["argv"] = list(sys.argv)
            return code

    parent, _, _ = name.rpartition(".")
    if parent:
        pkg = types.ModuleType(parent)
        pkg.__path__ = []
        monkeypatch.setitem(sys.modules, parent, pkg)
    monkeypatch.setitem(sys.modules, name, _Fake())
    return seen


def test_dispatch_chrome_runner(monkeypatch):
    seen = _stub_module(monkeypatch, "chrome_engine.runner", 7)
    code = _dispatch_frozen_subcommand(
        ["MultiFox.exe", "-m", "chrome_engine.runner", "prof", "proxy", "windows"]
    )
    assert code == 7
    assert seen["argv"] == ["chrome_engine.runner", "prof", "proxy", "windows"]


def test_dispatch_chrome_runner_needs_module_name(monkeypatch):
    # "-m" with anything else is not a runner invocation.
    assert _dispatch_frozen_subcommand(["MultiFox.exe", "-m", "something.else"]) is None


@pytest.mark.parametrize(
    "runner_arg",
    [
        "runner.py",
        "C:\\Users\\x\\AppData\\Local\\Temp\\_MEI123456\\src\\services\\browser\\runner.py",
        "/tmp/_MEI123456/src/services/browser/runner.py",
    ],
)
def test_dispatch_camoufox_runner(monkeypatch, runner_arg):
    seen = _stub_module(monkeypatch, "src.services.browser.runner", 8)
    code = _dispatch_frozen_subcommand(["MultiFox.exe", runner_arg, "prof", "None", "windows"])
    assert code == 8
    assert seen["argv"] == ["runner.py", "prof", "None", "windows"]


def test_dispatch_cookie_tool(monkeypatch):
    seen = _stub_module(monkeypatch, "src.services.browser.cookie_tool", 9)
    code = _dispatch_frozen_subcommand(
        ["MultiFox.exe", "C:\\x\\cookie_tool.py", "export", "prof", "windows", "chrome"]
    )
    assert code == 9
    assert seen["argv"] == ["cookie_tool.py", "export", "prof", "windows", "chrome"]


def test_chrome_runner_main_usage(monkeypatch):
    # Real entry point, no browser: too few args -> usage + exit 1.
    from chrome_engine.runner import main as chrome_main

    monkeypatch.setattr(sys, "argv", ["chrome_engine.runner"])
    assert chrome_main() == 1


def test_camoufox_runner_main_usage(monkeypatch, capsys):
    # Real entry point (refactored __main__ block), no browser.
    from src.services.browser.runner import main as camoufox_main

    monkeypatch.setattr(sys, "argv", ["runner.py"])
    assert camoufox_main() == 1
    assert "Usage" in capsys.readouterr().out


def test_main_py_dispatches_chrome_runner_from_source():
    # End-to-end through the real main.py: the dispatch must fire before
    # the app (API server / GUI) starts, so this exits fast with the
    # runner's usage error instead of booting MultiFox.
    proc = subprocess.run(
        [sys.executable, "src/main.py", "-m", "chrome_engine.runner"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 1
    assert "Usage" in proc.stdout
