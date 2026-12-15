"""add usage and billing details

Revision ID: fb5f044c43f6
Revises: 0f80ad0c74b6
Create Date: 2026-12-15 21:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "fb5f044c43f6"
down_revision: Union[str, Sequence[str], None] = "0f80ad0c74b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("gateway_requests") as batch_op:
        batch_op.add_column(sa.Column("estimated_input_tokens", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("estimated_output_tokens", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("estimated_cost", sa.Numeric(20, 8), nullable=True))
        batch_op.add_column(sa.Column("input_price_snapshot", sa.Numeric(20, 8), nullable=True))
        batch_op.add_column(sa.Column("output_price_snapshot", sa.Numeric(20, 8), nullable=True))

    op.execute(
        """
        UPDATE gateway_requests
        SET input_price_snapshot = (
                SELECT models.input_price FROM models
                WHERE models.id = gateway_requests.model_id
            ),
            output_price_snapshot = (
                SELECT models.output_price FROM models
                WHERE models.id = gateway_requests.model_id
            )
        WHERE input_price_snapshot IS NULL OR output_price_snapshot IS NULL
        """
    )
    op.execute(
        """
        UPDATE gateway_requests
        SET estimated_input_tokens = (
                SELECT usage_records.input_tokens FROM usage_records
                WHERE usage_records.request_id = gateway_requests.id
                LIMIT 1
            ),
            estimated_output_tokens = (
                SELECT usage_records.output_tokens FROM usage_records
                WHERE usage_records.request_id = gateway_requests.id
                LIMIT 1
            ),
            estimated_cost = (
                SELECT usage_records.total_cost FROM usage_records
                WHERE usage_records.request_id = gateway_requests.id
                LIMIT 1
            )
        WHERE status = 'success' AND estimated_input_tokens IS NULL
        """
    )

    with op.batch_alter_table("usage_records") as batch_op:
        batch_op.add_column(
            sa.Column(
                "tenant_id",
                sa.UUID(),
                sa.ForeignKey("tenants.id"),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                "api_key_id",
                sa.UUID(),
                sa.ForeignKey("api_keys.id"),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                "model_id",
                sa.UUID(),
                sa.ForeignKey("models.id"),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                "provider_id",
                sa.UUID(),
                sa.ForeignKey("providers.id"),
                nullable=True,
            )
        )
        batch_op.add_column(sa.Column("provider_model_name", sa.String(length=200), nullable=True))
        batch_op.add_column(sa.Column("input_price", sa.Numeric(20, 8), nullable=True))
        batch_op.add_column(sa.Column("output_price", sa.Numeric(20, 8), nullable=True))
        batch_op.add_column(
            sa.Column(
                "currency",
                sa.String(length=3),
                server_default=sa.text("'INR'"),
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                "settlement_status",
                sa.String(length=30),
                server_default=sa.text("'settled'"),
                nullable=False,
            )
        )
        batch_op.create_index(
            "ix_usage_records_tenant_created",
            ["tenant_id", "created_at"],
        )
        batch_op.create_index(
            "ix_usage_records_model_created",
            ["model_id", "created_at"],
        )

    op.execute(
        """
        UPDATE usage_records
        SET tenant_id = (
                SELECT gateway_requests.tenant_id FROM gateway_requests
                WHERE gateway_requests.id = usage_records.request_id
            ),
            api_key_id = (
                SELECT gateway_requests.api_key_id FROM gateway_requests
                WHERE gateway_requests.id = usage_records.request_id
            ),
            model_id = (
                SELECT gateway_requests.model_id FROM gateway_requests
                WHERE gateway_requests.id = usage_records.request_id
            ),
            input_price = (
                SELECT gateway_requests.input_price_snapshot FROM gateway_requests
                WHERE gateway_requests.id = usage_records.request_id
            ),
            output_price = (
                SELECT gateway_requests.output_price_snapshot FROM gateway_requests
                WHERE gateway_requests.id = usage_records.request_id
            ),
            provider_id = (
                SELECT provider_attempts.provider_id FROM provider_attempts
                WHERE provider_attempts.request_id = usage_records.request_id
                  AND provider_attempts.status = 'success'
                LIMIT 1
            )
        WHERE tenant_id IS NULL OR model_id IS NULL OR provider_id IS NULL
        """
    )

    with op.batch_alter_table("wallet_transactions") as batch_op:
        batch_op.add_column(sa.Column("description", sa.String(length=500), nullable=True))
        batch_op.add_column(sa.Column("details", sa.JSON(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "created_by_user_id",
                sa.UUID(),
                sa.ForeignKey("users.id"),
                nullable=True,
            )
        )
        batch_op.create_index(
            "ix_wallet_transactions_wallet_created",
            ["wallet_id", "created_at"],
        )

    op.create_table(
        "billing_audit",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=True),
        sa.Column("wallet_id", sa.UUID(), nullable=True),
        sa.Column("reference_id", sa.String(length=255), nullable=True),
        sa.Column("action", sa.String(length=50), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("changed_by_user_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["changed_by_user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["wallet_id"], ["wallets.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_billing_audit_tenant_created",
        "billing_audit",
        ["tenant_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_billing_audit_tenant_created", table_name="billing_audit")
    op.drop_table("billing_audit")

    with op.batch_alter_table("wallet_transactions") as batch_op:
        batch_op.drop_index("ix_wallet_transactions_wallet_created")
        batch_op.drop_column("created_by_user_id")
        batch_op.drop_column("details")
        batch_op.drop_column("description")

    with op.batch_alter_table("usage_records") as batch_op:
        batch_op.drop_index("ix_usage_records_model_created")
        batch_op.drop_index("ix_usage_records_tenant_created")
        batch_op.drop_column("settlement_status")
        batch_op.drop_column("currency")
        batch_op.drop_column("output_price")
        batch_op.drop_column("input_price")
        batch_op.drop_column("provider_model_name")
        batch_op.drop_column("provider_id")
        batch_op.drop_column("model_id")
        batch_op.drop_column("api_key_id")
        batch_op.drop_column("tenant_id")

    with op.batch_alter_table("gateway_requests") as batch_op:
        batch_op.drop_column("output_price_snapshot")
        batch_op.drop_column("input_price_snapshot")
        batch_op.drop_column("estimated_cost")
        batch_op.drop_column("estimated_output_tokens")
        batch_op.drop_column("estimated_input_tokens")
