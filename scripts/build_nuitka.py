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
at all — the build passes --python-flag=no_docstrings (and no_asserts,
the Layer 1 -OO equivalent). Verify with scripts/check-nuitka-binary.py.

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
    parser.add_argument("--resume", action="store_true",
                        help="Do not wipe the previous build dir first; "
                             "SCons reuses already-compiled objects. Use "
                             "after an interrupted build.")
    args = parser.parse_args()

    archive = ensure_flet_archive()
    archive_name = archive.name

    # Flet icon data: flet.controls.material.icons (and the Cupertino
    # equivalent) load icons.json at runtime via importlib.resources, so
    # the JSON must sit next to the module in the dist dir. These are the
    # only data files in the flet package; --include-package-data would
    # also drag in __pycache__ .pyo files, so list them explicitly.
    import sysconfig
    site_packages = Path(sysconfig.get_path("purelib"))
    flet_icon_data = [
        site_packages / "flet" / "controls" / "material" / "icons.json",
        site_packages / "flet" / "controls" / "cupertino" / "cupertino_icons.json",
    ]
    for data_file in flet_icon_data:
        if not data_file.is_file():
            raise SystemExit(f"Missing Flet data file: {data_file}")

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
        "--assume-yes-for-downloads",
        f"--jobs={args.jobs}",
        "--enable-plugin=playwright",
        # Whole-package includes for deps that load submodules dynamically
        # (PEP 562 lazy __getattr__ / importlib by name), which Nuitka's
        # static analysis cannot see — without these the binary dies at
        # startup with ModuleNotFoundError:
        #   flet: ft.Theme etc. resolve via flet/__init__.__getattr__
        #         to flet.controls.* / flet.components.*
        #   uvicorn: Config/Server + loop/protocol classes by name
        #   aiohttp: lazy __getattr__ in aiohttp/__init__.py
        #   anyio: backends loaded by name (anyio._backends._asyncio)
        #   websockets: used by uvicorn + the Flet client connection
        "--include-package=flet",
        "--include-package=uvicorn",
        "--include-package=aiohttp",
        "--include-package=anyio",
        "--include-package=websockets",
        # ...but not aiohttp's test helpers (pytest plugin etc.), which
        # --include-package drags in and only slow the build down.
        "--nofollow-import-to=aiohttp.test_utils",
        "--nofollow-import-to=aiohttp.pytest_plugin",
        # No docstrings in the shipped binary (Layer 1's -OO equivalent:
        # docstrings leaked internal paths/DB names in the PyInstaller
        # build) and no asserts (defensive-only in this codebase; the
        # test suite passes under PYTHONOPTIMIZE=2).
        "--python-flag=no_docstrings",
        "--python-flag=no_asserts",
        f"--include-data-files={archive}=flet_desktop/app/{archive_name}",
        f"--include-data-dir={REPO_ROOT / 'src' / 'assets'}=src/assets",
    ]
    for data_file in flet_icon_data:
        rel = data_file.relative_to(site_packages)
        cmd.append(f"--include-data-files={data_file}={rel}")
    if not args.resume:
        # Fresh build: wipe the previous output dir first. (Skipped with
        # --resume so SCons can reuse already-compiled objects.)
        cmd.append("--remove-output")
    if not args.no_low_memory:
        cmd.append("--low-memory")
    if platform.system() == "Windows":
        cmd += [
            # MSVC (cl.exe) cannot compile the giant generated files:
            # module.playwright.sync_api._generated.c (212k lines) and
            # module.playwright.async_api._generated.c (281k lines) die
            # with fatal C1002 "compiler is out of heap space in pass 2"
            # — even with --jobs 2 + --low-memory, because ONE cl.exe
            # process blows its own heap on a single file. clang-cl
            # handles the same files (GitHub windows-latest ships LLVM;
            # clang-cl is ABI-compatible with MSVC, so MSVC-built
            # extensions still link).
            "--clang",
            # No console window on launch: without this Nuitka builds a
            # console-subsystem exe and Windows opens a black console
            # window next to the app on every double-click.
            "--windows-console-mode=disable",
            # Profile launch spawns the browser as
            #   [sys.executable, "-m", "chrome_engine.runner", ...]
            # (src/services/browser/process.py) — the app re-invokes
            # itself with -m. Nuitka's deployment mode blocks a frozen
            # exe doing that ("the program tried to call itself with
            # '-m' argument: 'chrome_engine.runner'") and the launch
            # fails; the error itself prescribes this flag, which keeps
            # deployment mode but disables just that check.
            "--no-deployment-flag=self",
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
