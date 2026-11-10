"""Data lives in a stable per-user dir, never next to the .exe.

Regression test for the ZIP-run data loss: the old CWD-relative
defaults ("profiles.json", "camoufox_data", "logs") meant a user who
ran the exe from inside the downloaded ZIP lost every profile on
close, because Windows extracts ZIPs to a %TEMP% folder it wipes.
"""

import importlib
import os
import pathlib
import subprocess
import sys

import pytest

import src.core.config as cfg

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_data_defaults_are_absolute_per_user_paths():
    """PROFILES_FILE / DATA_DIR / LOG_DIR share one absolute home dir.

    Runs in a subprocess with a scrubbed environment: the suite's
    conftest fixture points the in-process config at a tmp dir, so
    the real defaults can only be observed in a fresh interpreter.
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith("MULTIFOX_")}
    code = (
        "import os, pathlib, sys; sys.path.insert(0, '.');"
        "from src.core.config import PROFILES_FILE, DATA_DIR, LOG_DIR;"
        "print(PROFILES_FILE); print(DATA_DIR); print(LOG_DIR)"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        cwd=REPO_ROOT,
        timeout=60,
    )
    assert out.returncode == 0, out.stderr
    profiles_file, data_dir, log_dir = out.stdout.strip().splitlines()
    assert os.path.isabs(profiles_file)
    assert os.path.isabs(data_dir)
    assert os.path.isabs(log_dir)
    parent = pathlib.Path(profiles_file).parent
    assert pathlib.Path(data_dir).parent == parent
    assert pathlib.Path(log_dir).parent == parent
    assert pathlib.Path(profiles_file).name == "profiles.json"
    assert pathlib.Path(data_dir).name == "camoufox_data"
    assert pathlib.Path(log_dir).name == "logs"
    if os.name == "nt":
        assert parent.name == "MultiFox"
        assert str(parent).startswith(os.environ.get("APPDATA", ""))
    else:
        assert parent == pathlib.Path.home() / ".config" / "multifox"


def test_env_overrides_still_win(monkeypatch, tmp_path):
    """MULTIFOX_* overrides keep pointing at explicit paths (tests rely on this)."""
    monkeypatch.setenv("MULTIFOX_PROFILES_FILE", str(tmp_path / "p.json"))
    monkeypatch.setenv("MULTIFOX_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MULTIFOX_LOG_DIR", str(tmp_path / "logs"))
    reloaded = importlib.reload(cfg)
    try:
        assert str(tmp_path / "p.json") == reloaded.PROFILES_FILE
        assert str(tmp_path / "data") == reloaded.DATA_DIR
        assert str(tmp_path / "logs") == reloaded.LOG_DIR
    finally:
        # Restore the conftest layout before reloading again, or the
        # module would keep tmp paths / real defaults for later tests.
        monkeypatch.setenv("MULTIFOX_PROFILES_FILE", str(tmp_path / "profiles.json"))
        monkeypatch.setenv("MULTIFOX_DATA_DIR", str(tmp_path / "camoufox_data"))
        monkeypatch.setenv("MULTIFOX_LOG_DIR", str(tmp_path / "logs"))
        importlib.reload(cfg)


@pytest.mark.skipif(os.name == "nt", reason="POSIX-only HOME check")
def test_posix_default_data_dir():
    """On POSIX the base is ~/.config/multifox (Windows uses %APPDATA%\\MultiFox)."""
    assert cfg._default_data_dir() == str(pathlib.Path.home() / ".config" / "multifox")
