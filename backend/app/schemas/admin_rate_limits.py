from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RateLimitPolicyBase(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    tenant_id: Optional[UUID] = None
    api_key_id: Optional[UUID] = None
    requests_per_minute: Optional[int] = Field(default=None, ge=1)
    requests_per_day: Optional[int] = Field(default=None, ge=1)
    tokens_per_minute: Optional[int] = Field(default=None, ge=1)
    tokens_per_day: Optional[int] = Field(default=None, ge=1)
    max_concurrent_requests: Optional[int] = Field(default=None, ge=1)
    is_active: bool = True


class RateLimitPolicyCreate(RateLimitPolicyBase):
    pass


class RateLimitPolicyUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=150)
    requests_per_minute: Optional[int] = Field(default=None, ge=1)
    requests_per_day: Optional[int] = Field(default=None, ge=1)
    tokens_per_minute: Optional[int] = Field(default=None, ge=1)
    tokens_per_day: Optional[int] = Field(default=None, ge=1)
    max_concurrent_requests: Optional[int] = Field(default=None, ge=1)
    is_active: Optional[bool] = None


class RateLimitPolicyResponse(RateLimitPolicyBase):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    created_at: datetime
    updated_at: datetime
