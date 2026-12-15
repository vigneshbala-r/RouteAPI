"""add provider secrets and configuration audit

Revision ID: 0f80ad0c74b6
Revises: b7c1d2e3f4a5
Create Date: 2026-12-15 20:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0f80ad0c74b6"
down_revision: Union[str, Sequence[str], None] = "b7c1d2e3f4a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "providers",
        sa.Column("api_key_encrypted", sa.Text(), nullable=True),
    )
    op.add_column(
        "providers",
        sa.Column("api_key_hint", sa.String(length=20), nullable=True),
    )
    op.add_column(
        "providers",
        sa.Column("api_key_env_var", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "providers",
        sa.Column(
            "secret_version",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
    )
    op.add_column(
        "providers",
        sa.Column(
            "secret_rotated_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )

    op.create_table(
        "provider_config_audit",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("provider_id", sa.UUID(), nullable=False),
        sa.Column("changed_by_user_id", sa.UUID(), nullable=True),
        sa.Column("action", sa.String(length=50), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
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
        sa.ForeignKeyConstraint(["provider_id"], ["providers.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_provider_config_audit_provider_created",
        "provider_config_audit",
        ["provider_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_provider_config_audit_provider_created",
        table_name="provider_config_audit",
    )
    op.drop_table("provider_config_audit")
    op.drop_column("providers", "secret_rotated_at")
    op.drop_column("providers", "secret_version")
    op.drop_column("providers", "api_key_env_var")
    op.drop_column("providers", "api_key_hint")
    op.drop_column("providers", "api_key_encrypted")
