"""3C: AI pauses when the owner replies, and regulated-product flag (additive).

Revision ID: 0017
Revises: 0016

- conversations.ai_paused_until: nullable timestamp. While it is in the future the AI does not reply and autopilot skips the contact.
  Set by an owner reply (inbox or WhatsApp Business app echo), cleared by expiry or "Resume AI".
- products.restricted: not-null boolean, default false. An owner-set flag: a restricted product is never sent in a catalog
  message or payment link in a health workspace.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: Union[str, None] = "0016"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("ai_paused_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("products", sa.Column("restricted", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("products", "restricted")
    op.drop_column("conversations", "ai_paused_until")
