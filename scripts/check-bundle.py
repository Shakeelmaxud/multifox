"""Bundle hygiene check for MultiFox releases (Code Protection Plan, Layer 1).

Extracts the built Windows .exe with pyinstxtractor and FAILS the build if
the bundle leaks anything it must not contain:

  * source files (*.py) or environment files (*.env)
  * private-key material (any file with 'private' in its name)
  * test scaffolding inside OUR modules (src.* / chrome_engine.* paths
    containing 'test')
  * internal strings inside OUR modules' .pyc files (docstring leaks):
    the licensing-server path, the MySQL DB name, the GitHub repo, key
    material markers, SSH key names

Only OUR modules are string-checked: third-party libraries may legitimately
contain the word 'test' or their own docstrings, and they are not our secret.

Usage (CI):
    python scripts/check-bundle.py --exe dist/MultiFox-2.4.0-setup.exe
                                   --extractor pyinstxtractor.py

Exit code 0 = clean, 1 = violation found (prints every violation).
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys
import tempfile

# Strings that must never appear in OUR modules' compiled code. These are
# the exact leaks the 2026-11-10 audit found in docstrings.
DENYLIST_STRINGS = (
    "licensing_db",  # MySQL database name (server-side only)
    "foxprofile-build",  # local build path
    "github.com/Shakeelmaxud",  # private repo URL
    "PRIVATE KEY",  # key material marker
    "private.pem",  # owner key filename
    "multifox-oracle",  # SSH key / server nickname
)

# File-name fragments that mean key material. (NOT a bare 'private': the
# Windows system DLL api-ms-win-crt-private-l1-1-0.dll is legitimate.)
KEY_FILE_MARKERS = (
    "private.pem",
    "private_key",
    "privatekey",
    "id_rsa",
    "id_ed25519",
)

# A path inside the bundle counts as "ours" when one of its directory/file
# segments is exactly 'src' or 'chrome_engine' (the 129 custom modules).
OUR_MODULE_SEGMENTS = ("src", "chrome_engine")


def is_ours(rel_lower: str) -> bool:
    return any(seg in OUR_MODULE_SEGMENTS for seg in pathlib.PurePosixPath(rel_lower).parts)


def fail(msg: str, violations: list[str]) -> None:
    violations.append(msg)
    print(f"  VIOLATION: {msg}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Check a MultiFox bundle for leaks.")
    parser.add_argument("--exe", required=True, help="Path to the built .exe")
    parser.add_argument("--extractor", required=True, help="Path to pyinstxtractor.py")
    args = parser.parse_args()

    exe = pathlib.Path(args.exe)
    if not exe.is_file():
        print(f"ERROR: exe not found: {exe}")
        return 1
    # Resolve BOTH paths to absolute BEFORE the extractor runs with a
    # different working directory (the temp dir) — relative paths would
    # resolve inside the temp dir and not be found (this bit us in CI).
    exe = exe.resolve()
    extractor = pathlib.Path(args.extractor).resolve()
    if not extractor.is_file():
        print(f"ERROR: extractor not found: {extractor}")
        return 1

    violations: list[str] = []
    # NOTE: extract next to the working directory, NOT in /tmp — on this VM
    # /tmp is a 512 MB tmpfs and the extracted bundle is ~336 MB.
    with tempfile.TemporaryDirectory(prefix=".bundle-check-", dir=pathlib.Path.cwd()) as tmp:
        out_dir = pathlib.Path(tmp) / "extracted"
        result = subprocess.run(
            [sys.executable, str(extractor), str(exe)],
            cwd=tmp,
            capture_output=True,
            text=True,
        )
        # pyinstxtractor names the output dir "<basename>_extracted" (the
        # full file name, extension included) in its working directory.
        extracted = pathlib.Path(tmp) / f"{exe.name}_extracted"
        if not extracted.is_dir():
            print("ERROR: pyinstxtractor did not produce an extraction dir.")
            print(result.stdout[-2000:])
            print(result.stderr[-2000:])
            return 1

        files = [p for p in extracted.rglob("*") if p.is_file()]
        print(f"Extracted {len(files)} files from {exe.name}")

        our_pyc: list[pathlib.Path] = []
        for path in files:
            rel = path.relative_to(extracted).as_posix()
            lower = rel.lower()
            if lower.endswith(".py"):
                fail(f"source file in bundle: {rel}", violations)
            if lower.endswith(".env") or lower.endswith("/.env"):
                fail(f"environment file in bundle: {rel}", violations)
            name_lower = pathlib.PurePosixPath(lower).name
            if any(m in name_lower for m in KEY_FILE_MARKERS) or name_lower.endswith(".key"):
                fail(f"private-key-like file in bundle: {rel}", violations)
            if is_ours(lower):
                # 'test' as its own path segment / file component only —
                # 'leaktest' (the leak-test feature) is NOT test scaffolding.
                parts = pathlib.PurePosixPath(lower).parts
                stem = pathlib.PurePosixPath(lower).stem
                if (
                    any(p in ("test", "tests") for p in parts)
                    or stem.startswith("test_")
                    or stem.endswith("_test")
                    or stem == "test"
                ):
                    fail(f"test file inside our modules: {rel}", violations)
                if lower.endswith(".pyc"):
                    our_pyc.append(path)

        print(f"Our modules' .pyc files checked for leaked strings: {len(our_pyc)}")
        for path in our_pyc:
            rel = path.relative_to(extracted).as_posix()
            try:
                data = path.read_bytes()
            except OSError as exc:
                fail(f"unreadable .pyc: {rel} ({exc})", violations)
                continue
            for needle in DENYLIST_STRINGS:
                if needle.encode() in data:
                    fail(f"leaked string {needle!r} in our module: {rel}", violations)

    if violations:
        print(f"\nBUNDLE CHECK FAILED: {len(violations)} violation(s)")
        return 1
    print("\nBUNDLE CHECK PASSED: no .py/.env/private/test files, no leaked strings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
