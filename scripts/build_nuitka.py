#!/usr/bin/env python3
"""Build MultiFox with Nuitka (native compile) — replaces `flet pack`.

Cross-platform: run from the repo root with the project venv active.

    python scripts/build_nuitka.py [--jobs N] [--no-low-memory]

What it does:
  1. Works out the Flet desktop client archive for this platform
     (e.g. flet-windows.zip / flet-linux-ubuntu24.04-light-amd64.tar.gz)
     and downloads it from GitHub Releases if it is not already in
     build/nuitka/ (the archive is bundled so the app never has to
     download its UI runtime on first run).
  2. Runs Nuitka --standalone on src/main.py with:
       - src/assets bundled as data (ASSETS_DIR resolves to
         <dist>/src/assets at runtime)
       - the Flet client archive bundled at flet_desktop/app/<archive>
         (where flet_desktop.ensure_client_cached() looks for it)
       - the Playwright plugin (driver node binary + package data)
  3. Output: build/nuitka/main.dist/MultiFox[.exe] plus its data files.

Docstrings: Nuitka compiles to native code, so no .pyc/docstrings ship
at all. (The old PyInstaller build needed --optimize 2 for this; that
flag does not apply here.) Verify with scripts/check-nuitka-binary.py.

Windows note: Nuitka needs MSVC (present on GitHub windows-latest
runners). No patchelf is needed on Windows; on Linux, install it
(`apt install patchelf` or `pip install patchelf`).
"""

from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BUILD_DIR = REPO_ROOT / "build" / "nuitka"


def flet_client_archive() -> tuple[str, str]:
    """Return (archive filename, download URL) for this platform."""
    # Imported lazily so `--help` works without the venv's flet installed.
    from flet_desktop import get_artifact_filename
    from flet_desktop import version as flet_desktop_version

    name = get_artifact_filename()
    url = (
        "https://github.com/flet-dev/flet/releases/download/"
        f"v{flet_desktop_version.version}/{name}"
    )
    return name, url


def ensure_flet_archive() -> Path:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    name, url = flet_client_archive()
    path = BUILD_DIR / name
    if path.is_file() and path.stat().st_size > 0:
        print(f"Flet client archive already present: {path}")
        return path
    print(f"Downloading Flet client archive: {url}")
    urllib.request.urlretrieve(url, path)
    print(f"Downloaded {path} ({path.stat().st_size / 1e6:.1f} MB)")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build MultiFox with Nuitka.")
    parser.add_argument("--jobs", type=int, default=2,
                        help="C compiler jobs (default: 2; low-memory default)")
    parser.add_argument("--no-low-memory", action="store_true",
                        help="Disable Nuitka --low-memory (faster, more RAM).")
    parser.add_argument("--output-dir", default=str(BUILD_DIR),
                        help="Nuitka output dir (default: build/nuitka).")
    args = parser.parse_args()

    archive = ensure_flet_archive()
    archive_name = archive.name

    # App version, for the Windows file metadata.
    version = "2.4.0"
    for line in (REPO_ROOT / "pyproject.toml").read_text().splitlines():
        if line.startswith('version = "'):
            version = line.split('"')[1]
            break

    cmd = [
        sys.executable, "-m", "nuitka",
        "--standalone",
        f"--output-dir={args.output_dir}",
        "--output-filename=MultiFox",
        "--remove-output",
        "--assume-yes-for-downloads",
        f"--jobs={args.jobs}",
        "--enable-plugin=playwright",
        f"--include-data-files={archive}=flet_desktop/app/{archive_name}",
        f"--include-data-dir={REPO_ROOT / 'src' / 'assets'}=src/assets",
    ]
    if not args.no_low_memory:
        cmd.append("--low-memory")
    if platform.system() == "Windows":
        cmd += [
            f"--windows-company-name=Shakeel Ahmad",
            "--windows-product-name=MultiFox",
            f"--windows-file-version={version}.0",
            f"--windows-product-version={version}.0",
            "--windows-file-description=MultiFox - anti-detect browser profile manager",
            f"--windows-icon-from-ico={REPO_ROOT / 'src' / 'assets' / 'icon.ico'}",
        ]

    cmd.append(str(REPO_ROOT / "src" / "main.py"))
    print("Running:", " ".join(cmd))
    env = dict(os.environ)
    # Make sure a pip-installed patchelf (venv bin) is on PATH on Linux.
    venv_bin = str(Path(sys.executable).parent)
    env["PATH"] = venv_bin + os.pathsep + env.get("PATH", "")
    # gcc writes large assembler temp files to $TMPDIR (/tmp is often a
    # small tmpfs — 512 MB on this VM — which fills up and kills the build
    # with "No space left on device"). Point it at the build dir instead.
    tmpdir = Path(args.output_dir) / "tmp"
    tmpdir.mkdir(parents=True, exist_ok=True)
    env["TMPDIR"] = str(tmpdir)
    result = subprocess.run(cmd, cwd=REPO_ROOT, env=env)
    if result.returncode != 0:
        return result.returncode

    dist = Path(args.output_dir) / "main.dist"
    binary = dist / ("MultiFox.exe" if platform.system() == "Windows" else "MultiFox")
    print(f"Build OK: {binary} ({binary.stat().st_size / 1e6:.1f} MB)")
    print(f"Dist dir: {dist} ({sum(p.stat().st_size for p in dist.rglob('*') if p.is_file()) / 1e6:.0f} MB total)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
