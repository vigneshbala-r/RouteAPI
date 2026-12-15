
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    ForeignKey,
    Index,
    JSON,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPrimaryKeyMixin, TimestampMixin


class Wallet(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "wallets"
    __table_args__ = (
        UniqueConstraint("tenant_id", name="uq_wallet_tenant"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False
    )
    currency: Mapped[str] = mapped_column(
        String(3), default="INR", nullable=False
    )
    balance: Mapped[Decimal] = mapped_column(
        Numeric(20, 8), default=Decimal("0"), nullable=False
    )
    reserved_balance: Mapped[Decimal] = mapped_column(
        Numeric(20, 8), default=Decimal("0"), nullable=False
    )

    transactions = relationship("WalletTransaction", back_populates="wallet")
    audits = relationship("BillingAudit", back_populates="wallet")

    @property
    def available_balance(self) -> Decimal:
        return self.balance - self.reserved_balance


class WalletTransaction(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "wallet_transactions"
    __table_args__ = (
        Index(
            "ix_wallet_transactions_wallet_created",
            "wallet_id",
            "created_at",
        ),
    )

    wallet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wallets.id"), nullable=False
    )
    transaction_type: Mapped[str] = mapped_column(String(50), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    status: Mapped[str] = mapped_column(
        String(30), default="pending", nullable=False
    )
    reference_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(String(500))
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )

    wallet = relationship("Wallet", back_populates="transactions")
    created_by = relationship("User")


class BillingAudit(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Append-only billing action history. Never stores secrets."""

    __tablename__ = "billing_audit"
    __table_args__ = (
        Index("ix_billing_audit_tenant_created", "tenant_id", "created_at"),
    )

    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id")
    )
    wallet_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wallets.id")
    )
    reference_id: Mapped[str | None] = mapped_column(String(255))
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    changed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )

    tenant = relationship("Tenant")
    wallet = relationship("Wallet", back_populates="audits")
    changed_by = relationship("User")
