"""Smart onboarding: runs and draft items (additive, new tables only).

Revision ID: 0013
Revises: 0012

onboarding_runs: one setup run per workspace attempt (consent, inputs, progress, AI calls used, status).
onboarding_items: draft items the owner reviews before go-live. `applied_ref` stores the id of the record each applied item created,
so a repeated go-live never creates a duplicate.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0013'
down_revision: Union[str, None] = '0012'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'onboarding_runs',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),  # queued | running | ready | failed | cancelled
        sa.Column('industry', sa.String(length=40), nullable=True),
        sa.Column('industry_suggested', sa.String(length=40), nullable=True),
        sa.Column('consent_chat_history', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('consent_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('consent_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('inputs', sa.JSON(), nullable=False),
        sa.Column('progress', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('ai_calls_used', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_onboarding_runs_tenant_created', 'onboarding_runs', ['tenant_id', 'created_at'])

    op.create_table(
        'onboarding_items',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('run_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('onboarding_runs.id', ondelete='CASCADE'), nullable=False),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('type', sa.String(length=24), nullable=False),  # faq|price|policy|agent_settings|template|automation|segment|first_campaign
        sa.Column('payload', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),  # needs_review|ready|edited|disabled|applied|wont_fit
        sa.Column('why', sa.String(length=240), nullable=False, server_default=''),
        sa.Column('version', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('applied_ref', sa.JSON(), nullable=True),
        sa.Column('updated_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_onboarding_items_run', 'onboarding_items', ['run_id'])


def downgrade() -> None:
    op.drop_index('ix_onboarding_items_run', table_name='onboarding_items')
    op.drop_table('onboarding_items')
    op.drop_index('ix_onboarding_runs_tenant_created', table_name='onboarding_runs')
    op.drop_table('onboarding_runs')
