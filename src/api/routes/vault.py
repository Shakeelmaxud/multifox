"""Vault API: status, create, unlock, lock, change password, reset,
and the generic secrets store.

Routes
------
* ``GET    /vault/status``          — exists / locked / unlocked, counts.
* ``POST   /vault/create``          — ``{"password": "..."}``; first run.
* ``POST   /vault/unlock``          — ``{"password": "..."}``; wrong password -> 401.
* ``POST   /vault/lock``            — wipe the in-memory key.
* ``POST   /vault/change-password`` — ``{"old_password", "new_password"}``.
* ``POST   /vault/reset``           — wipe the vault entirely (requires unlock).
* ``GET    /vault/secrets``         — list stored secret keys.
* ``PUT    /vault/secrets/{key}``   — store a secret.
* ``GET    /vault/secrets/{key}``   — read a secret.
* ``DELETE /vault/secrets/{key}``   — delete a secret.

Locking: while a vault exists and is locked, the ``VaultLockMiddleware``
in ``src/api/app.py`` answers 423 to every other ``/api/v1`` route, so
these endpoints stay reachable while profile/secret operations are
refused. The secret routes also enforce the lock themselves, so they
stay safe if the router is ever mounted without the middleware.

Migration: a successful create or unlock moves proxy credentials out of
``profiles.json`` into the vault (``VaultService.migrate_profiles``).
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from ...services.vault import (
    VaultExistsError,
    VaultLockedError,
    VaultNotSetupError,
    VaultPasswordError,
    VaultService,
)
from ..schemas.vault import (
    ChangePasswordRequest,
    CreateVaultRequest,
    PasswordRequest,
    SecretKeysResponse,
    SecretRequest,
    SecretResponse,
    VaultStatusResponse,
)

router = APIRouter(prefix="/vault", tags=["vault"])

_service: VaultService | None = None


def get_vault_service() -> VaultService:
    """Process-wide VaultService (shared with the container/launcher)."""
    global _service  # noqa: PLW0603 - intentional lazy singleton, like licence
    if _service is None:
        _service = VaultService.shared()
    return _service


def set_vault_service(service: VaultService | None) -> None:
    """Replace the process-wide service (tests use a tmp-path instance)."""
    global _service  # noqa: PLW0603 - test hook, like licence's _service assignment
    _service = service


def _status_response(
    service: VaultService, migrated: list[str] | None = None
) -> VaultStatusResponse:
    data = service.status()
    return VaultStatusResponse(
        exists=data["exists"],
        locked=data["locked"],
        unlocked=data["unlocked"],
        secrets_count=data["secrets_count"],
        proxy_profiles=data["proxy_profiles"],
        migrated=migrated or [],
    )


def _migrate(request: Request, service: VaultService) -> list[str]:
    """Move proxy credentials into the vault after create/unlock.

    Best effort: the container's profile manager is the live one; if
    there is none (bare router in a test), migration is skipped.
    """
    container = getattr(request.app.state, "container", None)
    if container is None:
        return []
    try:
        return service.migrate_profiles(container.profile_manager)["migrated"]
    except Exception:  # noqa: BLE001 - migration must never fail an unlock
        return []


@router.get("/status", response_model=VaultStatusResponse)
def vault_status() -> VaultStatusResponse:
    return _status_response(get_vault_service())


@router.post("/create", response_model=VaultStatusResponse, status_code=201)
def vault_create(body: CreateVaultRequest, request: Request) -> VaultStatusResponse:
    service = get_vault_service()
    try:
        service.create(body.password)
    except VaultExistsError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except VaultPasswordError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return _status_response(service, _migrate(request, service))


@router.post("/unlock", response_model=VaultStatusResponse)
def vault_unlock(body: PasswordRequest, request: Request) -> VaultStatusResponse:
    service = get_vault_service()
    try:
        service.unlock(body.password)
    except VaultNotSetupError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except VaultPasswordError as e:
        raise HTTPException(status_code=401, detail=str(e)) from e
    return _status_response(service, _migrate(request, service))


@router.post("/lock", response_model=VaultStatusResponse)
def vault_lock() -> VaultStatusResponse:
    service = get_vault_service()
    service.lock()
    return _status_response(service)


@router.post("/change-password", response_model=VaultStatusResponse)
def vault_change_password(body: ChangePasswordRequest) -> VaultStatusResponse:
    service = get_vault_service()
    try:
        service.change_password(body.old_password, body.new_password)
    except VaultNotSetupError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except VaultPasswordError as e:
        raise HTTPException(status_code=401, detail=str(e)) from e
    return _status_response(service)


@router.post("/reset", response_model=VaultStatusResponse)
def vault_reset() -> VaultStatusResponse:
    """Wipe the vault entirely. Requires unlock; there is no recovery
    from a reset — or from a forgotten master password — by design."""
    service = get_vault_service()
    try:
        service.reset()
    except VaultLockedError as e:
        raise HTTPException(status_code=423, detail=str(e)) from e
    return _status_response(service)


@router.get("/secrets", response_model=SecretKeysResponse)
def list_secrets() -> SecretKeysResponse:
    service = get_vault_service()
    try:
        return SecretKeysResponse(keys=service.list_secret_keys())
    except VaultNotSetupError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except VaultLockedError as e:
        raise HTTPException(status_code=423, detail=str(e)) from e


@router.put("/secrets/{key}", response_model=SecretResponse)
def put_secret(key: str, body: SecretRequest) -> SecretResponse:
    service = get_vault_service()
    try:
        service.set_secret(key, body.value)
    except VaultNotSetupError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except VaultLockedError as e:
        raise HTTPException(status_code=423, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return SecretResponse(key=key, value=body.value)


@router.get("/secrets/{key}", response_model=SecretResponse)
def get_secret(key: str) -> SecretResponse:
    service = get_vault_service()
    try:
        value = service.get_secret(key)
    except VaultNotSetupError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except VaultLockedError as e:
        raise HTTPException(status_code=423, detail=str(e)) from e
    if value is None:
        raise HTTPException(status_code=404, detail=f"No secret stored for key '{key}'")
    return SecretResponse(key=key, value=value)


@router.delete("/secrets/{key}", response_model=SecretKeysResponse)
def delete_secret(key: str) -> SecretKeysResponse:
    service = get_vault_service()
    try:
        service.delete_secret(key)
        return SecretKeysResponse(keys=service.list_secret_keys())
    except VaultNotSetupError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except VaultLockedError as e:
        raise HTTPException(status_code=423, detail=str(e)) from e
