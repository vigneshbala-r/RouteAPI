"""add provider request id to provider attempts

Revision ID: d16df7e0f12b
Revises: 3bb55c7e8971
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d16df7e0f12b"
down_revision: Union[str, Sequence[str], None] = "3bb55c7e8971"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "provider_attempts",
        sa.Column(
            "provider_request_id",
            sa.String(length=255),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column(
        "provider_attempts",
        "provider_request_id",
    )
