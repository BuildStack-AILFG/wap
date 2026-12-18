"""Public plans become Starter, Pro, Premium and Premium Plus (data only, no schema change).

Revision ID: 0011
Revises: 0010

What changes, by row (the internal ids do not change, so no tenant's plan_id changes):
  growth  name Growth -> Pro           (same prices, quotas and features as Growth had)
  pro     name Pro    -> Premium       (the content planned for Pro in Phase 0)
  premium name Premium -> Premium Plus (the content planned for Premium in Phase 0; every feature)
  pro, premium: is_public = true
  enterprise: is_public = false        (not on the public price list any more; Enterprise workspaces keep their plan)
  starter: unchanged. scale: unchanged (still hidden).

Only names and visibility flags change here. The prices, quotas and features already stored on those rows are correct.
Downgrade puts the names and flags back the way 0010 left them.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = '0011'
down_revision: Union[str, None] = '0010'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE plans SET name = 'Pro' WHERE id = 'growth'")
    op.execute("UPDATE plans SET name = 'Premium', is_public = true WHERE id = 'pro'")
    op.execute("UPDATE plans SET name = 'Premium Plus', is_public = true WHERE id = 'premium'")
    op.execute("UPDATE plans SET is_public = false WHERE id = 'enterprise'")


def downgrade() -> None:
    op.execute("UPDATE plans SET name = 'Growth' WHERE id = 'growth'")
    op.execute("UPDATE plans SET name = 'Pro', is_public = false WHERE id = 'pro'")
    op.execute("UPDATE plans SET name = 'Premium', is_public = false WHERE id = 'premium'")
    op.execute("UPDATE plans SET is_public = true WHERE id = 'enterprise'")
