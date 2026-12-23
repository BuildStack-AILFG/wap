"""Template quota: adds the max_templates key to each plan's quotas (additive, existing keys untouched).

Revision ID: 0014
Revises: 0013

Only the new key is written, and only where it is missing, so every existing quota value stays as it is.
Existing templates above the limit are never deleted or blocked: the limit is enforced only when a new template is created.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = '0014'
down_revision: Union[str, None] = '0013'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# plan id -> max_templates. free and trial match starter; scale and enterprise are unlimited (same value as the rest of the catalog).
LIMITS = {"free": 10, "trial": 10, "starter": 10, "growth": 25, "pro": 50, "premium": 100, "scale": 999999, "enterprise": 999999}


def upgrade() -> None:
    for plan_id, limit in LIMITS.items():
        op.execute(
            "UPDATE plans SET quotas = (quotas::jsonb || jsonb_build_object('max_templates', %d))::json "
            "WHERE id = '%s' AND NOT (quotas::jsonb ? 'max_templates')" % (limit, plan_id)
        )


def downgrade() -> None:
    op.execute("UPDATE plans SET quotas = (quotas::jsonb - 'max_templates')::json")
