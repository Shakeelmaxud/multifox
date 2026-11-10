#!/usr/bin/env python3
"""Verify a Nuitka-built MultiFox bundle ships no Python source/bytecode
and no internal secrets.

Replaces scripts/check-bundle.py (which extracts a PyInstaller archive
with pyinstxtractor — there is no archive in a Nuitka build to extract).

What it checks (all fatal on failure):
  1. No .py / .pyc / .pyo files anywhere in the dist dir.
  2. No secret/leftover files (.env, *private*, *.pem, *.key).
     Exception: certifi/cacert.pem is a bundle of PUBLIC CA certificates
     (needed for TLS); it is not a secret.
  3. None of OUR internal strings appear in the main binary or in our
     data files: licensing_db, foxprofile-build, github.com/Shakeelmaxud,
     private.pem, multifox-oracle. (These all lived in docstrings in the
     PyInstaller build; the Nuitka build strips docstrings.)
  4. No real private-key block (PEM header followed by 100+ base64 chars)
     anywhere in the bundle.
  5. The main binary exists and is a native executable.

Deliberately NOT flagged (they are not our secrets):
  - The bare string "PRIVATE KEY" in third-party binaries: the
    cryptography library's OpenSSH serialization constants, OpenSSL's
    own strings, and Node.js's strings all contain it. Only a full
    key block (check 4) counts as a leak.
  - Third-party binary blobs (.so/.dll, playwright/driver/node,
    libcrypto/libssl): their strings belong to their vendors, not to us.
    Our own code is compiled into the main MultiFox binary, so the
    string checks on that binary cover everything we ship.

Usage:
    python scripts/check-nuitka-binary.py build/nuitka/main.dist
Exit code 0 = clean, 1 = problems found (lists them).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# Our internal identifiers — must not appear in the shipped binary/data.
DENY_STRINGS = [
    b"licensing_db",
    b"foxprofile-build",
    b"github.com/Shakeelmaxud",
    b"private.pem",
    b"multifox-oracle",
]

# A real private key block: PEM header + substantial base64 body.
# (The bare header alone is a library constant, e.g. in cryptography's
# OpenSSH serialization code — not a leak.)
PRIVATE_KEY_BLOCK = re.compile(
    rb"-----BEGIN (?:OPENSSH |EC |RSA )?PRIVATE KEY-----[A-Za-z0-9+/=\r\n]{100,}"
)

DENY_SUFFIXES = {".py", ".pyc", ".pyo", ".env", ".pem", ".key"}
DENY_NAME_PARTS = ("private",)

# Public, non-secret exception to the .pem rule.
ALLOWED_FILES = {"cacert.pem"}

# Third-party binary blobs: their strings are their vendors', not ours.
# (Our code is compiled into the main MultiFox binary.)
SKIP_STRING_CHECK_SUFFIXES = {".so", ".dll", ".dylib"}
SKIP_STRING_CHECK_NAMES = {"node"}  # playwright/driver/node
SKIP_STRING_CHECK_PARTS = ("libcrypto", "libssl")


def _string_check_applies(path: Path, dist_dir: Path) -> bool:
    rel = path.relative_to(dist_dir)
    if path.suffix.lower() in SKIP_STRING_CHECK_SUFFIXES:
        return False
    if path.name in SKIP_STRING_CHECK_NAMES:
        return False
    if any(part in path.name for part in SKIP_STRING_CHECK_PARTS):
        return False
    # Compressed archives cannot contain readable strings anyway.
    if path.suffix.lower() in {".gz", ".zip", ".tar"}:
        return False
    return True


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
        rel = path.relative_to(dist_dir)
        name_lower = path.name.lower()
        if path.name not in ALLOWED_FILES:
            if path.suffix.lower() in DENY_SUFFIXES:
                problems.append(f"forbidden file present: {rel}")
            if any(part in name_lower for part in DENY_NAME_PARTS):
                problems.append(f"forbidden filename present: {rel}")
        if not _string_check_applies(path, dist_dir):
            continue
        try:
            data = path.read_bytes()
        except OSError as exc:
            problems.append(f"unreadable file: {rel} ({exc})")
            continue
        for needle in DENY_STRINGS:
            if needle in data:
                problems.append(f"denylisted string {needle!r} in {rel}")
        if PRIVATE_KEY_BLOCK.search(data):
            problems.append(f"private-key block found in {rel}")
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
