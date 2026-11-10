"""Test isolation: every test's app data lives in its own tmp dir.

Config defaults are absolute per-user paths (see src/core/config.py:
%APPDATA%\\MultiFox, ~/.config/multifox). Without this fixture the
suite would read and write the developer's REAL profile store while
tests run — the preloaded-extension tests once installed an add-on
into ~/.config/multifox and a later run found it there.

The fixture points the config module AND every src module that
already imported the constants (manager, extensions, router,
runner, vault, ...) at this test's tmp dir, in the old CWD-relative
layout (profiles.json / camoufox_data / logs) so existing fixtures
that chdir to tmp_path keep working unchanged. Tests that set their
own paths (manager_in_tmp et al.) patch the same attributes
afterwards and win during their test.
"""

import sys

import pytest

import src.core.config as cfg


@pytest.fixture(autouse=True)
def _isolate_app_data(tmp_path, monkeypatch):
    data_dir = str(tmp_path / "camoufox_data")
    profiles_file = str(tmp_path / "profiles.json")
    log_dir = str(tmp_path / "logs")
    monkeypatch.setenv("MULTIFOX_DATA_DIR", data_dir)
    monkeypatch.setenv("MULTIFOX_PROFILES_FILE", profiles_file)
    monkeypatch.setenv("MULTIFOX_LOG_DIR", log_dir)
    monkeypatch.setattr(cfg, "DATA_DIR", data_dir)
    monkeypatch.setattr(cfg, "PROFILES_FILE", profiles_file)
    monkeypatch.setattr(cfg, "LOG_DIR", log_dir)
    for mod in list(sys.modules.values()):
        if mod is None:
            continue
        name = getattr(mod, "__name__", "")
        if name != "src" and not name.startswith("src."):
            continue
        for attr, value in (
            ("DATA_DIR", data_dir),
            ("PROFILES_FILE", profiles_file),
            ("LOG_DIR", log_dir),
        ):
            if hasattr(mod, attr):
                monkeypatch.setattr(mod, attr, value)
