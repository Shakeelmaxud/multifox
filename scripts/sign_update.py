#!/usr/bin/env python3
"""Owner tool: generate the MultiFox update keypair and sign releases.

The update private key is the crown jewel for updates: whoever holds it
can sign a release the app will install. This script therefore:

* stores the private key OUTSIDE the repo (default
  ``~/workspace/foxprofile-build/update-owner/``) and REFUSES to write it
  anywhere inside the repo;
* never prints the private key.

This is a SEPARATE keypair from the licence keys
(``scripts/generate_licence_key.py``): the licence keypair mints customer
keys, this one signs release manifests. Never share the two.

Manifest format (what the app verifies)::

    {
      "version": "2.5.0",
      "url": "https://github.com/Shakeelmaxud/multifox/releases/download/v2.5.0/MultiFox-2.5.0-setup.exe",
      "sha256": "<hex SHA-256 of the .exe>",
      "signature": "<base64 Ed25519 signature>"
    }

The signature covers the canonical bytes ``b"{version}\\n{sha256}\\n{url}"``
(see ``src/services/update/manifest.py::canonical_bytes``). Changing the
version, the hash or the download URL invalidates it.

Usage (run from anywhere; the script finds the repo itself)::

    # 1. Generate the keypair ONCE. Paste the printed PUBLIC key into
    #    src/services/update/keys.py as UPDATE_PUBLIC_KEY_B64 and ship it.
    python scripts/sign_update.py init

    # 2. Sign a release (after GitHub Actions built the .exe). The manifest
    #    is attached to the GitHub Release as update-manifest.json; the app
    #    fetches it from UPDATE_MANIFEST_URL (see src/core/config.py).
    python scripts/sign_update.py sign --exe MultiFox-2.5.0-setup.exe \\
        --version 2.5.0 \\
        --url https://github.com/Shakeelmaxud/multifox/releases/download/v2.5.0/MultiFox-2.5.0-setup.exe

    # 3. Check a manifest without installing anything.
    python scripts/sign_update.py verify --manifest update-manifest.json

    # 3b. Also check the installer file itself against the manifest hash:
    # signature-only verification cannot catch a tampered .exe (the
    # signature covers the manifest's sha256 field, not the file), so pass
    # --exe to hash the file and compare it to the manifest.
    python scripts/sign_update.py verify --manifest update-manifest.json \\
        --exe MultiFox-2.5.0-setup.exe

    # A different key directory (still must be outside the repo):
    python scripts/sign_update.py init --key-dir /secure/path/update-owner
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import pathlib
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from src.services.update.keys import (  # noqa: E402
    InvalidUpdateSignatureError,
    UpdateKeyError,
    b64_encode,
    generate_keypair,
    load_private_key,
    sign_canonical,
)
from src.services.update.manifest import (  # noqa: E402
    ManifestError,
    UpdateManifest,
    canonical_bytes,
    parse_manifest,
    verify_manifest,
)

DEFAULT_KEY_DIR = pathlib.Path.home() / "workspace" / "foxprofile-build" / "update-owner"
PRIVATE_KEY_FILE = "private.pem"
PUBLIC_KEY_FILE = "public.txt"


def _resolve_key_dir(raw: str | None) -> pathlib.Path:
    key_dir = pathlib.Path(raw).expanduser() if raw else DEFAULT_KEY_DIR
    resolved = key_dir.resolve()
    repo = REPO_ROOT.resolve()
    if resolved == repo or repo in resolved.parents:
        raise SystemExit(
            "REFUSED: the private key must NEVER live inside the repo.\n"
            f"  key dir: {resolved}\n"
            f"  repo:    {repo}\n"
            "Pass --key-dir pointing outside the repo "
            f"(default: {DEFAULT_KEY_DIR})."
        )
    return resolved


def cmd_init(args: argparse.Namespace) -> int:
    key_dir = _resolve_key_dir(args.key_dir)
    private_path = key_dir / PRIVATE_KEY_FILE
    if private_path.exists() and not args.force:
        print(f"Private key already exists: {private_path}")
        print("Refusing to overwrite. Use --force only if you are sure the old")
        print("keypair is retired (all manifests signed with it stop verifying).")
        return 1
    key_dir.mkdir(parents=True, exist_ok=True)
    private_pem, public_b64 = generate_keypair()
    private_path.write_bytes(private_pem)
    with contextlib.suppress(OSError):
        private_path.chmod(0o600)
    (key_dir / PUBLIC_KEY_FILE).write_text(public_b64 + "\n", encoding="utf-8")
    print(f"Keypair generated in: {key_dir}")
    print(f"  private key: {private_path}  (KEEP SECRET — never share, never commit)")
    print(f"  public key:  {key_dir / PUBLIC_KEY_FILE}")
    print()
    print("Paste this public key into src/services/update/keys.py as UPDATE_PUBLIC_KEY_B64:")
    print(f"  {public_b64}")
    return 0


def cmd_sign(args: argparse.Namespace) -> int:
    key_dir = _resolve_key_dir(args.key_dir)
    private_path = key_dir / PRIVATE_KEY_FILE
    if not private_path.exists():
        print(f"No private key at {private_path}. Run 'init' first.")
        return 1
    exe_path = pathlib.Path(args.exe)
    if not exe_path.is_file():
        print(f"No such file: {exe_path}")
        return 1
    private_key = load_private_key(private_path.read_bytes())
    digest = hashlib.sha256()
    with exe_path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 256)
            if not chunk:
                break
            digest.update(chunk)
    manifest = UpdateManifest(
        version=args.version,
        url=args.url,
        sha256=digest.hexdigest(),
        signature="",  # filled in below
    )
    signature = sign_canonical(canonical_bytes(manifest), private_key)
    manifest = UpdateManifest(
        version=manifest.version,
        url=manifest.url,
        sha256=manifest.sha256,
        signature=b64_encode(signature),
    )
    out_path = pathlib.Path(args.out)
    out_path.write_text(
        json.dumps(manifest.to_dict(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Manifest written: {out_path}")
    print(f"  version:   {manifest.version}")
    print(f"  url:       {manifest.url}")
    print(f"  sha256:    {manifest.sha256}")
    print("Attach it to the GitHub Release as update-manifest.json.")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    manifest_path = pathlib.Path(args.manifest)
    try:
        manifest = parse_manifest(manifest_path.read_bytes())
    except ManifestError as exc:
        print(f"INVALID manifest: {exc}")
        return 1
    if args.public_key:
        public_b64 = args.public_key
    else:
        key_dir = _resolve_key_dir(args.key_dir)
        public_path = key_dir / PUBLIC_KEY_FILE
        if not public_path.exists():
            print(f"No public key at {public_path}. Run 'init' first or pass --public-key.")
            return 1
        public_b64 = public_path.read_text(encoding="utf-8").strip()
    try:
        verify_manifest(manifest, public_b64)
    except (InvalidUpdateSignatureError, UpdateKeyError) as exc:
        print(f"INVALID signature: {exc}")
        return 1
    print("VALID manifest:")
    print(f"  version: {manifest.version}")
    print(f"  url:     {manifest.url}")
    print(f"  sha256:  {manifest.sha256}")
    if args.exe:
        # The signature covers the manifest's sha256 field, not the file:
        # without this check a tampered .exe still verifies as VALID.
        exe_path = pathlib.Path(args.exe)
        if not exe_path.is_file():
            print(f"INVALID: no such installer file: {exe_path}")
            return 1
        digest = hashlib.sha256()
        with exe_path.open("rb") as handle:
            while True:
                chunk = handle.read(1024 * 256)
                if not chunk:
                    break
                digest.update(chunk)
        actual = digest.hexdigest()
        if actual != manifest.sha256:
            print("INVALID: installer hash does not match the manifest:")
            print(f"  manifest: {manifest.sha256}")
            print(f"  file:     {actual}")
            return 1
        print(f"  exe hash matches the manifest: {exe_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="MultiFox update owner tool (keypair + release signing)."
    )
    # --key-dir lives on each subparser (not the top level): argparse only
    # accepts it after the subcommand name, which is the documented form.
    key_dir_help = f"owner key directory (default: {DEFAULT_KEY_DIR}); must be outside the repo"
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="generate the owner Ed25519 update keypair (once)")
    p_init.add_argument("--force", action="store_true", help="overwrite an existing keypair")
    p_init.add_argument("--key-dir", default=None, help=key_dir_help)
    p_init.set_defaults(func=cmd_init)

    p_sign = sub.add_parser("sign", help="sign a release .exe into update-manifest.json")
    p_sign.add_argument("--exe", required=True, help="path to the built installer .exe")
    p_sign.add_argument("--version", required=True, help="release version, e.g. 2.5.0")
    p_sign.add_argument(
        "--url", required=True, help="public download URL of the .exe (the release asset URL)"
    )
    p_sign.add_argument(
        "--out",
        default="update-manifest.json",
        help="manifest output path (default: update-manifest.json)",
    )
    p_sign.add_argument("--key-dir", default=None, help=key_dir_help)
    p_sign.set_defaults(func=cmd_sign)

    p_verify = sub.add_parser("verify", help="verify a manifest's signature (no install)")
    p_verify.add_argument("--manifest", required=True, help="path to update-manifest.json")
    p_verify.add_argument(
        "--exe",
        default=None,
        help="also hash this installer .exe and fail unless it matches the manifest sha256 "
        "(signature-only verification cannot catch a tampered .exe)",
    )
    p_verify.add_argument(
        "--public-key", default=None, help="base64 public key (else: public.txt in --key-dir)"
    )
    p_verify.add_argument("--key-dir", default=None, help=key_dir_help)
    p_verify.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
