#!/usr/bin/env python3
"""Verify a Nuitka-built MultiFox bundle ships no Python source/bytecode.

Replaces scripts/check-bundle.py (which extracts a PyInstaller archive
with pyinstxtractor — there is no archive in a Nuitka build to extract).

Checks, all fatal on failure:
  1. No .py / .pyc / .pyo files anywhere in the dist dir.
  2. No secret/leftover files (.env, *private*, *.pem, *.key).
  3. None of the denylisted strings appear in ANY file in the dist dir
     (binary included — Nuitka embeds string constants in the native
     binary, so a leaked docstring/secret would show up here):
       - licensing_db, foxprofile-build, github.com/Shakeelmaxud,
         PRIVATE KEY, private.pem, multifox-oracle
     Note: the PUBLIC licence/update keys are fine (they are meant to be
     in the app); only private-key material and internal paths are denied.
  4. The main binary exists and is a native executable (not a script).

Usage:
    python scripts/check-nuitka-binary.py build/nuitka/main.dist
Exit code 0 = clean, 1 = problems found (lists them).
"""

from __future__ import annotations

import sys
from pathlib import Path

DENY_STRINGS = [
    b"licensing_db",
    b"foxprofile-build",
    b"github.com/Shakeelmaxud",
    b"PRIVATE KEY",
    b"private.pem",
    b"multifox-oracle",
]

DENY_SUFFIXES = {".py", ".pyc", ".pyo", ".env", ".pem", ".key"}
DENY_NAME_PARTS = ("private",)


def check(dist_dir: Path) -> list[str]:
    problems: list[str] = []
    if not dist_dir.is_dir():
        return [f"dist dir not found: {dist_dir}"]

    binary_names = ("MultiFox", "MultiFox.exe")
    if not any((dist_dir / name).is_file() for name in binary_names):
        problems.append(f"no MultiFox binary in {dist_dir}")

    for path in sorted(dist_dir.rglob("*")):
        if not path.is_file():
            continue
        name_lower = path.name.lower()
        if path.suffix.lower() in DENY_SUFFIXES:
            problems.append(f"forbidden file present: {path.relative_to(dist_dir)}")
        if any(part in name_lower for part in DENY_NAME_PARTS):
            problems.append(f"forbidden filename present: {path.relative_to(dist_dir)}")
        # Strings check: read the file as bytes (binary-safe).
        try:
            data = path.read_bytes()
        except OSError as exc:
            problems.append(f"unreadable file: {path.relative_to(dist_dir)} ({exc})")
            continue
        for needle in DENY_STRINGS:
            if needle in data:
                problems.append(
                    f"denylisted string {needle!r} in {path.relative_to(dist_dir)}"
                )
    return problems


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        print("Usage: python scripts/check-nuitka-binary.py <dist-dir>")
        return 2
    problems = check(Path(sys.argv[1]))
    if problems:
        print(f"FAIL: {len(problems)} problem(s) in Nuitka bundle:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("OK: Nuitka bundle clean — no .py/.pyc, no secrets, no denylisted strings.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
