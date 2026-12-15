from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

from app.services.provider_secrets import (
    ProviderSecretError,
    validate_base_url,
    validate_env_var_name,
)


ALLOWED_PROVIDER_TYPES = {"openai_compatible"}


def _secret_value(value: SecretStr | None) -> str | None:
    return value.get_secret_value() if value is not None else None


class ProviderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    provider_type: str = Field(min_length=1, max_length=50)
    base_url: str | None = Field(default=None, max_length=500)
    api_key: SecretStr | None = None
    api_key_env_var: str | None = Field(default=None, max_length=100)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("name cannot be blank")
        return clean

    @field_validator("provider_type")
    @classmethod
    def validate_provider_type(cls, value: str) -> str:
        clean = value.strip().lower()
        if clean not in ALLOWED_PROVIDER_TYPES:
            raise ValueError(
                "provider_type must be one of: " + ", ".join(sorted(ALLOWED_PROVIDER_TYPES))
            )
        return clean

    @field_validator("base_url")
    @classmethod
    def validate_url(cls, value: str | None) -> str | None:
        try:
            return validate_base_url(value, required=False)
        except ProviderSecretError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("api_key_env_var")
    @classmethod
    def validate_env_var(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return validate_env_var_name(value)
        except ProviderSecretError as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode="after")
    def require_secret_source(self):
        api_key = _secret_value(self.api_key)
        if api_key is not None and not api_key.strip():
            raise ValueError("api_key cannot be blank")
        if api_key and self.api_key_env_var:
            raise ValueError("Provide api_key or api_key_env_var, not both")
        if not api_key and not self.api_key_env_var:
            raise ValueError("Provide api_key or api_key_env_var")
        return self


class ProviderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    provider_type: str
    base_url: str | None
    is_active: bool
    has_api_key: bool
    api_key_hint: str | None
    api_key_env_var: str | None
    secret_version: int
    secret_rotated_at: datetime | None


class ProviderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    provider_type: str | None = Field(default=None, min_length=1, max_length=50)
    base_url: str | None = Field(default=None, max_length=500)
    is_active: bool | None = None
    api_key: SecretStr | None = None
    api_key_env_var: str | None = Field(default=None, max_length=100)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip()
        if not clean:
            raise ValueError("name cannot be blank")
        return clean

    @field_validator("provider_type")
    @classmethod
    def validate_provider_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip().lower()
        if clean not in ALLOWED_PROVIDER_TYPES:
            raise ValueError(
                "provider_type must be one of: " + ", ".join(sorted(ALLOWED_PROVIDER_TYPES))
            )
        return clean

    @field_validator("base_url")
    @classmethod
    def validate_url(cls, value: str | None) -> str | None:
        # None means "not provided" for PATCH; explicit nulls are rejected below.
        return value

    @field_validator("api_key_env_var")
    @classmethod
    def validate_env_var(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return validate_env_var_name(value)
        except ProviderSecretError as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode="before")
    @classmethod
    def reject_explicit_nulls(cls, data):
        if isinstance(data, dict):
            for field in (
                "name",
                "provider_type",
                "base_url",
                "is_active",
                "api_key",
                "api_key_env_var",
            ):
                if field in data and data[field] is None:
                    raise ValueError(f"{field} cannot be null")
        return data

    @model_validator(mode="after")
    def validate_update(self):
        api_key = _secret_value(self.api_key)
        if api_key is not None and not api_key.strip():
            raise ValueError("api_key cannot be blank")
        if api_key and self.api_key_env_var:
            raise ValueError("Provide api_key or api_key_env_var, not both")
        if self.base_url is not None:
            try:
                self.base_url = validate_base_url(self.base_url, required=True)
            except ProviderSecretError as exc:
                raise ValueError(str(exc)) from exc
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")
        return self


class ProviderSecretRotationRequest(BaseModel):
    api_key: SecretStr | None = None
    api_key_env_var: str | None = Field(default=None, max_length=100)

    @field_validator("api_key_env_var")
    @classmethod
    def validate_env_var(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return validate_env_var_name(value)
        except ProviderSecretError as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode="after")
    def require_one_source(self):
        api_key = _secret_value(self.api_key)
        if bool(api_key) == bool(self.api_key_env_var):
            raise ValueError("Provide exactly one of api_key or api_key_env_var")
        return self


class ProviderConnectivityResponse(BaseModel):
    ok: bool
    status_code: int | None = None
    latency_ms: int | None = None
    error: str | None = None


class ProviderConfigAuditResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    provider_id: UUID
    changed_by_user_id: UUID | None
    action: str
    details: dict[str, Any]
    created_at: datetime


class ModelCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    display_name: str = Field(min_length=1, max_length=150)
    input_price: Decimal = Field(ge=0, max_digits=20, decimal_places=8)
    output_price: Decimal = Field(ge=0, max_digits=20, decimal_places=8)


class ModelResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    display_name: str
    input_price: Decimal
    output_price: Decimal
    is_active: bool


class ModelUpdate(BaseModel):
    display_name: str | None = Field(
        default=None, min_length=1, max_length=150
    )
    input_price: Decimal | None = Field(
        default=None, ge=0, max_digits=20, decimal_places=8
    )
    output_price: Decimal | None = Field(
        default=None, ge=0, max_digits=20, decimal_places=8
    )
    is_active: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_explicit_nulls(cls, data):
        if isinstance(data, dict):
            for field in (
                "display_name",
                "input_price",
                "output_price",
                "is_active",
            ):
                if field in data and data[field] is None:
                    raise ValueError(f"{field} cannot be null")

        return data


class ProviderModelCreate(BaseModel):
    provider_id: UUID
    model_id: UUID
    provider_model_name: str = Field(min_length=1, max_length=200)
    priority: int = Field(default=1, ge=1)


class ProviderModelResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    provider_id: UUID
    model_id: UUID
    provider_model_name: str
    priority: int
    is_active: bool
