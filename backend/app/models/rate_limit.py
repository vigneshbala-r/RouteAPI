import uuid

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPrimaryKeyMixin, TimestampMixin


class RateLimitPolicy(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Configurable quota/rate limit policy.

    Scope precedence (most specific wins):
      1) api_key
      2) tenant
      3) global (tenant_id/api_key_id both NULL)
    """

    __tablename__ = "rate_limit_policies"
    __table_args__ = (
        UniqueConstraint("tenant_id", "api_key_id", name="uq_rate_limit_scope"),
    )

    name: Mapped[str] = mapped_column(String(150), nullable=False)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=True
    )
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("api_keys.id"), nullable=True
    )

    # Requests
    requests_per_minute: Mapped[int | None] = mapped_column(Integer, nullable=True)
    requests_per_day: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Token budgets (estimated/requested + settled actual)
    tokens_per_minute: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens_per_day: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Concurrency
    max_concurrent_requests: Mapped[int | None] = mapped_column(Integer, nullable=True)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
