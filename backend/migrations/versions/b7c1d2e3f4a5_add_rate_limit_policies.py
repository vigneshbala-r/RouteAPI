"""add rate limit policies

Revision ID: b7c1d2e3f4a5
Revises: a512980a7365
Create Date: 2026-12-15 18:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b7c1d2e3f4a5'
down_revision: Union[str, Sequence[str], None] = 'a512980a7365'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'rate_limit_policies',
        sa.Column('name', sa.String(length=150), nullable=False),
        sa.Column('tenant_id', sa.UUID(), nullable=True),
        sa.Column('api_key_id', sa.UUID(), nullable=True),
        sa.Column('requests_per_minute', sa.Integer(), nullable=True),
        sa.Column('requests_per_day', sa.Integer(), nullable=True),
        sa.Column('tokens_per_minute', sa.Integer(), nullable=True),
        sa.Column('tokens_per_day', sa.Integer(), nullable=True),
        sa.Column('max_concurrent_requests', sa.Integer(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['api_key_id'], ['api_keys.id'], ),
        sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tenant_id', 'api_key_id', name='uq_rate_limit_scope')
    )
    # Optional lookup indexes
    op.create_index('ix_rate_limit_policies_tenant_id', 'rate_limit_policies', ['tenant_id'])
    op.create_index('ix_rate_limit_policies_api_key_id', 'rate_limit_policies', ['api_key_id'])


def downgrade() -> None:
    op.drop_index('ix_rate_limit_policies_api_key_id', table_name='rate_limit_policies')
    op.drop_index('ix_rate_limit_policies_tenant_id', table_name='rate_limit_policies')
    op.drop_table('rate_limit_policies')
