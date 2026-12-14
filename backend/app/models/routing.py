
import uuid

from sqlalchemy import Boolean, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPrimaryKeyMixin, TimestampMixin


class RoutingPolicy(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "routing_policies"

    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    strategy: Mapped[str] = mapped_column(
        String(50), default="priority", nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    policy_models = relationship(
        "RoutingPolicyModel", back_populates="routing_policy"
    )


class RoutingPolicyModel(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "routing_policy_models"
    __table_args__ = (
        UniqueConstraint(
            "routing_policy_id",
            "provider_model_id",
            name="uq_routing_policy_provider_model",
        ),
    )

    routing_policy_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("routing_policies.id"),
        nullable=False,
    )
    provider_model_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("provider_models.id"),
        nullable=False,
    )
    priority: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    routing_policy = relationship(
        "RoutingPolicy", back_populates="policy_models"
    )
    provider_model = relationship("ProviderModel")
