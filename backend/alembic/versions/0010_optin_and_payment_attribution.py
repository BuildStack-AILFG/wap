"""Contact opt-in record and payment-link attribution (additive, nullable, no backfill).

Revision ID: 0010
Revises: 0009

contacts: whatsapp_opt_in, opt_in_source, opt_in_at. (opted_out and opted_out_at already exist and are reused.)
payment_links: conversation_id, source, broadcast_id, automation_flow_id, each with an index. Foreign keys use ON DELETE SET NULL,
so deleting a conversation, broadcast or flow never deletes a payment link.

Nothing reads these columns for decisions yet. Existing rows stay NULL.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0010'
down_revision: Union[str, None] = '0009'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('contacts', sa.Column('whatsapp_opt_in', sa.Boolean(), nullable=True))
    op.add_column('contacts', sa.Column('opt_in_source', sa.Text(), nullable=True))
    op.add_column('contacts', sa.Column('opt_in_at', sa.DateTime(timezone=True), nullable=True))

    op.add_column('payment_links', sa.Column('conversation_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column('payment_links', sa.Column('source', sa.String(length=16), nullable=True))
    op.add_column('payment_links', sa.Column('broadcast_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column('payment_links', sa.Column('automation_flow_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key('fk_payment_links_conversation_id', 'payment_links', 'conversations', ['conversation_id'], ['id'], ondelete='SET NULL')
    op.create_foreign_key('fk_payment_links_broadcast_id', 'payment_links', 'broadcasts', ['broadcast_id'], ['id'], ondelete='SET NULL')
    op.create_foreign_key('fk_payment_links_automation_flow_id', 'payment_links', 'automation_flows', ['automation_flow_id'], ['id'], ondelete='SET NULL')
    op.create_index('ix_payment_links_conversation_id', 'payment_links', ['conversation_id'])
    op.create_index('ix_payment_links_broadcast_id', 'payment_links', ['broadcast_id'])
    op.create_index('ix_payment_links_automation_flow_id', 'payment_links', ['automation_flow_id'])


def downgrade() -> None:
    op.drop_index('ix_payment_links_automation_flow_id', table_name='payment_links')
    op.drop_index('ix_payment_links_broadcast_id', table_name='payment_links')
    op.drop_index('ix_payment_links_conversation_id', table_name='payment_links')
    op.drop_constraint('fk_payment_links_automation_flow_id', 'payment_links', type_='foreignkey')
    op.drop_constraint('fk_payment_links_broadcast_id', 'payment_links', type_='foreignkey')
    op.drop_constraint('fk_payment_links_conversation_id', 'payment_links', type_='foreignkey')
    op.drop_column('payment_links', 'automation_flow_id')
    op.drop_column('payment_links', 'broadcast_id')
    op.drop_column('payment_links', 'source')
    op.drop_column('payment_links', 'conversation_id')

    op.drop_column('contacts', 'opt_in_at')
    op.drop_column('contacts', 'opt_in_source')
    op.drop_column('contacts', 'whatsapp_opt_in')
