"""Revenue autopilot: plays, standing authorizations, autopilot sends and opportunity snapshots (additive, new tables only).

Revision ID: 0015
Revises: 0014

autopilot_plays: one row per tenant and play key, with the standing authorization fields.
autopilot_sends: one row per autopilot decision (sent, failed or skipped with a reason) and its outcome.
autopilot_snapshots: the latest "money on the table" scan per tenant.
Nothing existing is altered, so no plan, quota or price changes.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0015'
down_revision: Union[str, None] = '0014'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'autopilot_plays',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('play_key', sa.String(32), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('settings', sa.JSON(), nullable=False),
        sa.Column('template_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('whatsapp_templates.id', ondelete='SET NULL'), nullable=True),
        sa.Column('status', sa.String(24), nullable=False, server_default='none'),
        sa.Column('approved_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('rules_snapshot', sa.JSON(), nullable=True),
        sa.Column('first_batch_status', sa.String(16), nullable=False, server_default='none'),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('tenant_id', 'play_key', name='uq_autopilot_plays_tenant_key'),
    )
    op.create_index('ix_autopilot_plays_tenant_id', 'autopilot_plays', ['tenant_id'])

    op.create_table(
        'autopilot_sends',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('play_key', sa.String(32), nullable=False),
        sa.Column('contact_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('contacts.id', ondelete='SET NULL'), nullable=True),
        sa.Column('ref_type', sa.String(24), nullable=True),
        sa.Column('ref_id', sa.String(64), nullable=True),
        sa.Column('authorization_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('autopilot_plays.id', ondelete='SET NULL'), nullable=True),
        sa.Column('message_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('messages.id', ondelete='SET NULL'), nullable=True),
        sa.Column('template_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('whatsapp_templates.id', ondelete='SET NULL'), nullable=True),
        sa.Column('in_window', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('cost_estimate', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('sent_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('outcome', sa.String(16), nullable=False, server_default='sent'),
        sa.Column('recovered_amount', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('skipped_reason', sa.String(64), nullable=True),
        sa.Column('detail', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index('ix_autopilot_sends_tenant_contact_sent', 'autopilot_sends', ['tenant_id', 'contact_id', 'sent_at'])
    op.create_index('ix_autopilot_sends_tenant_play_sent', 'autopilot_sends', ['tenant_id', 'play_key', 'sent_at'])

    op.create_table(
        'autopilot_snapshots',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('computed_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('data', sa.JSON(), nullable=False),
    )
    op.create_index('ix_autopilot_snapshots_tenant_id', 'autopilot_snapshots', ['tenant_id'])


def downgrade() -> None:
    op.drop_index('ix_autopilot_snapshots_tenant_id', table_name='autopilot_snapshots')
    op.drop_table('autopilot_snapshots')
    op.drop_index('ix_autopilot_sends_tenant_play_sent', table_name='autopilot_sends')
    op.drop_index('ix_autopilot_sends_tenant_contact_sent', table_name='autopilot_sends')
    op.drop_table('autopilot_sends')
    op.drop_index('ix_autopilot_plays_tenant_id', table_name='autopilot_plays')
    op.drop_table('autopilot_plays')
