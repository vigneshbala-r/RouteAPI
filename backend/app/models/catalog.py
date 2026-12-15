
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPrimaryKeyMixin, TimestampMixin


class Provider(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "providers"

    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    provider_type: Mapped[str] = mapped_column(String(50), nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(500))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Provider API secrets are encrypted at rest. Responses expose only hints.
    api_key_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    api_key_hint: Mapped[str | None] = mapped_column(String(20), nullable=True)
    api_key_env_var: Mapped[str | None] = mapped_column(String(100), nullable=True)
    secret_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    secret_rotated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    provider_models = relationship("ProviderModel", back_populates="provider")
    config_audit = relationship(
        "ProviderConfigAudit",
        back_populates="provider",
        order_by="ProviderConfigAudit.created_at.desc()",
    )

    @property
    def has_api_key(self) -> bool:
        return bool(self.api_key_encrypted or self.api_key_env_var)


class Model(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "models"

    name: Mapped[str] = mapped_column(String(150), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(150), nullable=False)
    input_price: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    output_price: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    provider_models = relationship("ProviderModel", back_populates="model")


class ProviderModel(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "provider_models"
    __table_args__ = (
        UniqueConstraint("provider_id", "model_id", name="uq_provider_model"),
    )

    provider_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("providers.id"), nullable=False
    )
    model_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("models.id"), nullable=False
    )
    provider_model_name: Mapped[str] = mapped_column(String(200), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    provider = relationship("Provider", back_populates="provider_models")
    model = relationship("Model", back_populates="provider_models")


class ProviderConfigAudit(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Append-only provider configuration history. Never stores raw secrets."""

    __tablename__ = "provider_config_audit"
    __table_args__ = (
        Index("ix_provider_config_audit_provider_created", "provider_id", "created_at"),
    )

    provider_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("providers.id"), nullable=False
    )
    changed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )

    provider = relationship("Provider", back_populates="config_audit")
