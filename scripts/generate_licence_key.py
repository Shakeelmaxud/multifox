#!/usr/bin/env python3
"""Owner tool: generate the MultiFox licence keypair and mint licence keys.

The private key is the crown jewel: whoever holds it can mint unlimited
valid keys. This script therefore:

* stores the private key OUTSIDE the repo (default
  ``~/workspace/foxprofile-build/licence-owner/``) and REFUSES to write it
  anywhere inside the repo;
* keeps a local registry (``licence-registry.json`` next to the private
  key, owner-side only) of every key minted: key_id, customer, expiry;
* never prints the private key.

Usage (run from anywhere; the script finds the repo itself)::

    # 1. Generate the keypair ONCE. Paste the printed PUBLIC key into
    #    src/services/licence/keys.py as PUBLIC_KEY_B64 and ship the app.
    python scripts/generate_licence_key.py init

    # 2. Mint a key for a customer (default plan pro, 365 days).
    python scripts/generate_licence_key.py mint --customer "Ayesha <ayesha@example.com>"
    python scripts/generate_licence_key.py mint --customer "Bob" --expiry-days 30

    # 3. Check a key without activating it anywhere.
    python scripts/generate_licence_key.py verify --key "MF1-..."

    # A different key directory (still must be outside the repo):
    python scripts/generate_licence_key.py init --key-dir /secure/path/licence-owner

Renewal: mint a fresh key for the same customer (new key_id) and send it to
them; or extend the expiry server-side with ``licence-server/admin.py``.
Revocation is server-side only (``licence-server/admin.py revoke``).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import pathlib
import sys
from datetime import date, timedelta

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from src.services.licence.keys import (  # noqa: E402
    ExpiredKeyError,
    InvalidKeyError,
    generate_keypair,
    load_private_key,
    mint_key,
    parse_key,
    verify_key,
)

DEFAULT_KEY_DIR = pathlib.Path.home() / "workspace" / "foxprofile-build" / "licence-owner"
PRIVATE_KEY_FILE = "private.pem"
PUBLIC_KEY_FILE = "public.txt"
REGISTRY_FILE = "licence-registry.json"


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


def _load_registry(key_dir: pathlib.Path) -> list[dict]:
    path = key_dir / REGISTRY_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _save_registry(key_dir: pathlib.Path, entries: list[dict]) -> None:
    (key_dir / REGISTRY_FILE).write_text(
        json.dumps(entries, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def cmd_init(args: argparse.Namespace) -> int:
    key_dir = _resolve_key_dir(args.key_dir)
    private_path = key_dir / PRIVATE_KEY_FILE
    if private_path.exists() and not args.force:
        print(f"Private key already exists: {private_path}")
        print("Refusing to overwrite. Use --force only if you are sure the old")
        print("keypair is retired (all keys minted with it stop verifying).")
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
    print("Paste this public key into src/services/licence/keys.py as PUBLIC_KEY_B64:")
    print(f"  {public_b64}")
    return 0


def cmd_mint(args: argparse.Namespace) -> int:
    key_dir = _resolve_key_dir(args.key_dir)
    private_path = key_dir / PRIVATE_KEY_FILE
    if not private_path.exists():
        print(f"No private key at {private_path}. Run 'init' first.")
        return 1
    private_key = load_private_key(private_path.read_bytes())
    expiry = date.today() + timedelta(days=args.expiry_days)
    key = mint_key(private_key, args.customer, expiry, plan=args.plan)
    payload = parse_key(key)["payload"]
    registry = _load_registry(key_dir)
    registry.append(
        {
            "key_id": payload["key_id"],
            "customer": payload["customer"],
            "plan": payload["plan"],
            "expiry": payload["expiry"],
            "created": payload["created"],
        }
    )
    _save_registry(key_dir, registry)
    print("Licence key (send ONLY this to the customer):")
    print(f"  {key}")
    print(f"  key_id:   {payload['key_id']}")
    print(f"  customer: {payload['customer']}")
    print(f"  plan:     {payload['plan']}")
    print(f"  expiry:   {payload['expiry']} ({args.expiry_days} days)")
    print(f"Recorded in: {key_dir / REGISTRY_FILE}")
    print("Also register it on the licence server so duplicate use is detected")
    print(" (on the VM, from /opt/licensing-server):")
    print(
        f"  node admin.js create --key {payload['key_id']} "
        f"--customer {payload['customer']!r} --expiry {payload['expiry']}"
    )
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    key_dir = _resolve_key_dir(args.key_dir)
    if args.public_key:
        public_b64 = args.public_key
    else:
        public_path = key_dir / PUBLIC_KEY_FILE
        if not public_path.exists():
            print(f"No public key at {public_path}. Run 'init' first or pass --public-key.")
            return 1
        public_b64 = public_path.read_text(encoding="utf-8").strip()
    try:
        payload = verify_key(args.key, public_key_b64=public_b64)
    except ExpiredKeyError as exc:
        print(f"EXPIRED: {exc}")
        return 1
    except InvalidKeyError as exc:
        print(f"INVALID: {exc}")
        return 1
    print("VALID key:")
    for field in ("key_id", "customer", "plan", "expiry", "created"):
        print(f"  {field}: {payload[field]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="MultiFox licence owner tool (keypair + key minting)."
    )
    # --key-dir lives on each subparser (not the top level): argparse only
    # accepts it after the subcommand name, which is the documented form
    # (same fix as scripts/sign_update.py). A top-level --key-dir was
    # silently unusable: `mint --key-dir /path` failed with
    # "unrecognized arguments", while `--key-dir /path mint` worked.
    key_dir_help = f"owner key directory (default: {DEFAULT_KEY_DIR}); must be outside the repo"
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="generate the owner Ed25519 keypair (once)")
    p_init.add_argument("--force", action="store_true", help="overwrite an existing keypair")
    p_init.add_argument("--key-dir", default=None, help=key_dir_help)
    p_init.set_defaults(func=cmd_init)

    p_mint = sub.add_parser("mint", help="mint a licence key for a customer")
    p_mint.add_argument("--customer", required=True, help="customer name/email")
    p_mint.add_argument("--expiry-days", type=int, default=365, help="default: 365")
    p_mint.add_argument("--plan", default="pro", choices=["pro"])
    p_mint.add_argument("--key-dir", default=None, help=key_dir_help)
    p_mint.set_defaults(func=cmd_mint)

    p_verify = sub.add_parser("verify", help="verify a key (no activation, no network)")
    p_verify.add_argument("--key", required=True, help="the MF1-... key string")
    p_verify.add_argument(
        "--public-key", default=None, help="base64 public key (else: public.txt in --key-dir)"
    )
    p_verify.add_argument("--key-dir", default=None, help=key_dir_help)
    p_verify.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
