from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ProviderHealthResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider_id: UUID
    provider_name: str | None = None
    circuit_state: str
    failure_count: int
    success_count: int
    generation: int
    opened_at: datetime | None = None
    last_failure_at: datetime | None = None
    next_attempt_at: datetime | None = None
    probe_started_at: datetime | None = None
    updated_at: datetime
