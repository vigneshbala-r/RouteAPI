
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RoutingPolicyCreate(BaseModel):
    tenant_id: UUID | None = None
    name: str = Field(min_length=1, max_length=150)
    strategy: Literal["priority"] = "priority"
    is_active: bool = True


class RoutingPolicyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    is_active: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_explicit_nulls(cls, data):
        if isinstance(data, dict):
            for field in ("name", "is_active"):
                if field in data and data[field] is None:
                    raise ValueError(f"{field} cannot be null")
        return data


class RoutingPolicyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID | None
    name: str
    strategy: str
    is_active: bool


class RoutingPolicyModelCreate(BaseModel):
    provider_model_id: UUID
    priority: int = Field(default=1, ge=1)
    is_enabled: bool = True


class RoutingPolicyModelUpdate(BaseModel):
    priority: int | None = Field(default=None, ge=1)
    is_enabled: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_explicit_nulls(cls, data):
        if isinstance(data, dict):
            for field in ("priority", "is_enabled"):
                if field in data and data[field] is None:
                    raise ValueError(f"{field} cannot be null")
        return data


class RoutingPolicyModelResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    routing_policy_id: UUID
    provider_model_id: UUID
    priority: int
    is_enabled: bool
