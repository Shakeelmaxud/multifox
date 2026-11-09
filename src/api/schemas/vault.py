"""Pydantic schemas for the vault API (``src/api/routes/vault.py``)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from ...services.vault import MIN_PASSWORD_LENGTH


class PasswordRequest(BaseModel):
    password: str = Field(..., min_length=1, description="Master password.")


class CreateVaultRequest(BaseModel):
    password: str = Field(
        ...,
        min_length=MIN_PASSWORD_LENGTH,
        description="Master password for the new vault.",
    )


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., min_length=1, description="Current master password.")
    new_password: str = Field(
        ...,
        min_length=MIN_PASSWORD_LENGTH,
        description="New master password.",
    )


class VaultStatusResponse(BaseModel):
    exists: bool = Field(..., description="A vault has been created.")
    locked: bool = Field(..., description="Vault exists and the key is not in memory.")
    unlocked: bool = Field(..., description="Vault exists and the key is in memory.")
    secrets_count: int | None = Field(
        None,
        description="Stored generic secrets (None while locked — only knowable after decrypt).",
    )
    proxy_profiles: list[str] = Field(
        default_factory=list,
        description="Profile names whose proxy credentials live in the vault.",
    )
    migrated: list[str] = Field(
        default_factory=list,
        description="Profiles whose proxy credentials were migrated by this call.",
    )


class SecretRequest(BaseModel):
    value: str = Field(..., description="Secret value to store.")


class SecretResponse(BaseModel):
    key: str
    value: str


class SecretKeysResponse(BaseModel):
    keys: list[str] = Field(default_factory=list)
