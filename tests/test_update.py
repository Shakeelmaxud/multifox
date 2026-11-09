"""Auto-update tests: signature, hash, versions, offline, staging.

No real network is used: the service's ``opener`` is a fake ``urlopen``
served from a URL->bytes mapping, and manifests are signed in-test with a
fresh Ed25519 keypair (the app's embedded placeholder key is never used).
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error

import pytest

from src.services.update import UpdateError, UpdateService
from src.services.update.keys import (
    InvalidUpdateSignatureError,
    b64_encode,
    generate_keypair,
    load_private_key,
    sign_canonical,
)
from src.services.update.manifest import (
    ManifestError,
    UpdateManifest,
    _fallback_parse,
    canonical_bytes,
    compare_versions,
    is_newer_version,
    parse_manifest,
    verify_manifest,
)

MANIFEST_URL = "https://example.invalid/update-manifest.json"
ASSET_URL = "https://example.invalid/releases/download/v2.5.0/MultiFox-2.5.0-setup.exe"
EXE_BYTES = b"MZ" + b"\x00" * 1024 + b"fake-installer"


class _FakeResponse:
    """Minimal urlopen response: read() in chunks + context manager."""

    def __init__(self, data: bytes):
        self._buf = io.BytesIO(data)

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _opener_factory(mapping: dict):
    def opener(url, timeout=None):
        if url not in mapping:
            raise urllib.error.URLError(f"unexpected URL: {url}")
        value = mapping[url]
        if isinstance(value, Exception):
            raise value
        return _FakeResponse(value)

    return opener


def _signed_manifest(private, version="2.5.0", url=ASSET_URL, sha256=None) -> dict:
    sha = sha256 if sha256 is not None else hashlib.sha256(EXE_BYTES).hexdigest()
    manifest = UpdateManifest(version=version, url=url, sha256=sha, signature="")
    signature = sign_canonical(canonical_bytes(manifest), private)
    return {
        "version": version,
        "url": url,
        "sha256": sha,
        "signature": b64_encode(signature),
    }


@pytest.fixture
def keypair():
    private_pem, public_b64 = generate_keypair()
    return load_private_key(private_pem), public_b64


@pytest.fixture
def mapping(keypair):
    private, _public = keypair
    return {
        MANIFEST_URL: json.dumps(_signed_manifest(private)).encode(),
        ASSET_URL: EXE_BYTES,
    }


def _service(tmp_path, keypair, mapping, current_version="2.4.0", launcher=None):
    _private, public_b64 = keypair
    return UpdateService(
        manifest_url=MANIFEST_URL,
        data_dir=tmp_path,
        public_key_b64=public_b64,
        current_version=current_version,
        opener=_opener_factory(mapping),
        launcher=launcher,
    )


# --- happy path --------------------------------------------------------------


def test_valid_signature_and_hash_stage(tmp_path, keypair, mapping):
    service = _service(tmp_path, keypair, mapping)
    status = service.check()
    assert status["state"] == "available"
    assert status["available_version"] == "2.5.0"

    status = service.download()
    assert status["state"] == "staged"
    assert status["staged_version"] == "2.5.0"
    staged_path = tmp_path / "updates" / "MultiFox-2.5.0-setup.exe"
    assert staged_path.read_bytes() == EXE_BYTES
    assert json.loads((tmp_path / "updates" / "state.json").read_text())["version"] == "2.5.0"


def test_staged_state_survives_restart(tmp_path, keypair, mapping):
    service = _service(tmp_path, keypair, mapping)
    service.check()
    service.download()
    fresh = _service(tmp_path, keypair, mapping)
    assert fresh.status()["state"] == "staged"
    assert fresh.status()["staged_version"] == "2.5.0"


def test_tampered_staged_file_is_discarded(tmp_path, keypair, mapping):
    service = _service(tmp_path, keypair, mapping)
    service.check()
    service.download()
    staged = tmp_path / "updates" / "MultiFox-2.5.0-setup.exe"
    staged.write_bytes(b"tampered")
    fresh = _service(tmp_path, keypair, mapping)
    assert fresh.status()["state"] == "idle"
    assert fresh.status()["staged_version"] is None


# --- signature / hash rejection ----------------------------------------------


def test_tampered_signature_rejected(tmp_path, keypair, mapping):
    private, _public = keypair
    manifest = _signed_manifest(private)
    # Flip one signature byte: the canonical triple is unchanged, the
    # signature no longer matches it.
    raw = bytearray(base64.b64decode(manifest["signature"]))
    raw[0] ^= 0xFF
    manifest["signature"] = base64.b64encode(bytes(raw)).decode()
    mapping[MANIFEST_URL] = json.dumps(manifest).encode()

    status = _service(tmp_path, keypair, mapping).check()
    assert status["state"] == "error"
    assert "signature" in (status["error"] or "").lower()
    assert status["available_version"] is None


def test_tampered_version_rejected(tmp_path, keypair, mapping):
    private, _public = keypair
    manifest = _signed_manifest(private)
    manifest["version"] = "2.5.1"  # signed as 2.5.0 — triple changed
    mapping[MANIFEST_URL] = json.dumps(manifest).encode()

    status = _service(tmp_path, keypair, mapping).check()
    assert status["state"] == "error"
    assert status["available_version"] is None


def test_tampered_url_rejected(tmp_path, keypair, mapping):
    private, _public = keypair
    manifest = _signed_manifest(private)
    manifest["url"] = "https://evil.example.invalid/MultiFox-2.5.0-setup.exe"
    mapping[MANIFEST_URL] = json.dumps(manifest).encode()

    status = _service(tmp_path, keypair, mapping).check()
    assert status["state"] == "error"


def test_wrong_sha256_rejected_on_download(tmp_path, keypair, mapping):
    private, _public = keypair
    # Manifest is validly signed, but for DIFFERENT bytes than the server
    # actually serves: the download must fail the hash check.
    manifest = _signed_manifest(
        private, sha256=hashlib.sha256(b"somebody else's bytes").hexdigest()
    )
    mapping[MANIFEST_URL] = json.dumps(manifest).encode()

    service = _service(tmp_path, keypair, mapping)
    assert service.check()["state"] == "available"
    with pytest.raises(UpdateError, match="SHA-256"):
        service.download()
    assert service.status()["state"] == "available"
    assert not (tmp_path / "updates" / "MultiFox-2.5.0-setup.exe").exists()


def test_wrong_key_rejected(tmp_path, keypair, mapping):
    # A manifest signed with ANOTHER keypair must not verify.
    other_private_pem, _other_public = generate_keypair()
    other_private = load_private_key(other_private_pem)
    mapping[MANIFEST_URL] = json.dumps(_signed_manifest(other_private)).encode()

    status = _service(tmp_path, keypair, mapping).check()
    assert status["state"] == "error"


# --- version comparison --------------------------------------------------------


@pytest.mark.parametrize(
    ("candidate", "current", "expected"),
    [
        ("2.5.0", "2.4.0", 1),
        ("2.4.0", "2.4.0", 0),
        ("2.3.9", "2.4.0", -1),
        ("2.4.1", "2.4.0", 1),
        ("2.10.0", "2.9.9", 1),  # numeric, not lexicographic
        ("1.0.0", "2.4.0", -1),
        ("2.4.0", "2.4", 0),
    ],
)
def test_version_comparison(candidate, current, expected):
    assert compare_versions(candidate, current) == expected
    assert is_newer_version(candidate, current) == (expected > 0)


@pytest.mark.parametrize("bad", ["", "banana", "1.0.x", "1..2"])
def test_invalid_versions_rejected(bad):
    with pytest.raises(ValueError):
        compare_versions(bad, "2.4.0")
    with pytest.raises(ValueError):
        compare_versions("2.5.0", bad)


def test_fallback_tuple_parser():
    assert _fallback_parse("2.5.0") == (2, 5, 0)
    assert _fallback_parse("2.4") == (2, 4)
    with pytest.raises(ValueError):
        _fallback_parse("banana")


def test_equal_and_older_are_up_to_date(tmp_path, keypair, mapping):
    private, _public = keypair
    for version in ("2.4.0", "2.3.9"):
        mapping[MANIFEST_URL] = json.dumps(_signed_manifest(private, version=version)).encode()
        status = _service(tmp_path, keypair, mapping).check()
        assert status["state"] == "up_to_date"
        assert status["available_version"] == version


# --- offline -------------------------------------------------------------------


def test_offline_check_is_silent(tmp_path, keypair):
    offline = _service(
        tmp_path,
        keypair,
        {MANIFEST_URL: urllib.error.URLError("no network")},
    )
    status = offline.check()  # must not raise
    assert status["state"] == "offline"
    assert status["current_version"] == "2.4.0"
    assert status["available_version"] is None


def test_offline_background_check_is_silent(tmp_path, keypair):
    offline = _service(
        tmp_path,
        keypair,
        {MANIFEST_URL: urllib.error.URLError("no network")},
    )
    offline.check_async()  # must not raise, must not hang the test
    deadline = time.monotonic() + 5
    while offline.status()["state"] == "checking" and time.monotonic() < deadline:
        time.sleep(0.05)
    assert offline.status()["state"] == "offline"


def test_download_without_update_raises(tmp_path, keypair, mapping):
    private, _public = keypair
    mapping[MANIFEST_URL] = json.dumps(_signed_manifest(private, version="2.4.0")).encode()
    service = _service(tmp_path, keypair, mapping)
    with pytest.raises(UpdateError):
        service.download()


# --- manifest parsing ------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        b"not json",
        b"[]",
        b"{}",
        json.dumps({"version": "2.5.0", "url": ASSET_URL, "sha256": "x" * 64}).encode(),
        json.dumps(
            {
                "version": "2.5.0",
                "url": ASSET_URL,
                "sha256": "not-hex",
                "signature": "AAAA",
            }
        ).encode(),
        json.dumps(
            {
                "version": "2.5.0",
                "url": "http://example.invalid/x.exe",
                "sha256": "a" * 64,
                "signature": "AAAA",
            }
        ).encode(),
        json.dumps(
            {
                "version": "banana",
                "url": ASSET_URL,
                "sha256": "a" * 64,
                "signature": "AAAA",
            }
        ).encode(),
    ],
)
def test_manifest_parse_errors(raw):
    with pytest.raises(ManifestError):
        parse_manifest(raw)


def test_manifest_verify_roundtrip(keypair):
    private, public_b64 = keypair
    manifest = parse_manifest(json.dumps(_signed_manifest(private)).encode())
    verify_manifest(manifest, public_b64)  # must not raise
    with pytest.raises(InvalidUpdateSignatureError):
        verify_manifest(manifest, generate_keypair()[1])


# --- install ---------------------------------------------------------------------


def test_dev_install_is_explicit_noop(tmp_path, keypair, mapping):
    launched: list = []
    service = _service(tmp_path, keypair, mapping, launcher=launched.append)
    assert not hasattr(sys, "frozen")  # dev mode in this test process
    service.check()
    service.download()
    result = service.prepare_install()
    assert result["installed"] is False
    assert result["mode"] == "dev"
    assert "development mode" in result["message"]
    assert launched == []  # nothing was launched


def test_packaged_install_launches_installer(tmp_path, keypair, mapping, monkeypatch):
    launched: list = []
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    service = _service(tmp_path, keypair, mapping, launcher=launched.append)
    service.check()
    service.download()
    result = service.prepare_install()
    assert result["installed"] is True
    assert result["mode"] == "packaged"
    assert len(launched) == 1
    assert str(launched[0]).endswith("MultiFox-2.5.0-setup.exe")


def test_install_without_staged_update_raises(tmp_path, keypair, mapping):
    service = _service(tmp_path, keypair, mapping)
    with pytest.raises(UpdateError):
        service.prepare_install()


# --- owner script round-trip -------------------------------------------------------


def test_sign_update_script_roundtrip(tmp_path):
    """init -> sign -> verify through the real owner script (no network)."""
    repo = pathlib.Path(__file__).resolve().parents[1]
    key_dir = tmp_path / "update-owner"
    exe = tmp_path / "MultiFox-2.5.0-setup.exe"
    exe.write_bytes(EXE_BYTES)
    manifest_path = tmp_path / "update-manifest.json"
    env = {"PYTHONPATH": str(repo), "PATH": os.environ["PATH"]}

    def run(*args):
        return subprocess.run(
            [sys.executable, str(repo / "scripts" / "sign_update.py"), *args],
            capture_output=True,
            text=True,
            cwd=repo,
            env=env,
        )

    init = run("init", "--key-dir", str(key_dir))
    assert init.returncode == 0, init.stdout + init.stderr
    assert (key_dir / "private.pem").exists()
    assert (key_dir / "public.txt").exists()

    sign = run(
        "sign",
        "--exe",
        str(exe),
        "--version",
        "2.5.0",
        "--url",
        ASSET_URL,
        "--key-dir",
        str(key_dir),
        "--out",
        str(manifest_path),
    )
    assert sign.returncode == 0, sign.stdout + sign.stderr
    manifest = json.loads(manifest_path.read_text())
    assert manifest["version"] == "2.5.0"
    assert manifest["sha256"] == hashlib.sha256(EXE_BYTES).hexdigest()

    verify = run("verify", "--manifest", str(manifest_path), "--key-dir", str(key_dir))
    assert verify.returncode == 0, verify.stdout + verify.stderr
    assert "VALID" in verify.stdout
