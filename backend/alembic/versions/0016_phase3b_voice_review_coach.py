"""Phase 3B: voice notes, review engine and AI coach (additive).

Revision ID: 0016
Revises: 0015

- plans.features: voice_notes, review_engine, ai_coach. ON for pro and premium, OFF for every other plan. Existing values win.
- plans.quotas: voice_minutes_per_month. pro 300, premium 1000, others 0. Existing values win.
- messages.transcript and messages.transcript_lang: nullable, set only for transcribed voice notes.
- coach_reports: one weekly AI coach report per tenant and week.
- coach_suggestions: draft FAQ items from a report. Nothing reaches the knowledge base until an owner accepts it.
Review-engine settings live in tenants.settings (JSON), so no table is needed for them.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0016'
down_revision: Union[str, None] = '0015'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_FEATURES = ("voice_notes", "review_engine", "ai_coach")
ON_PLANS = ("pro", "premium")
ALL_PLANS = ("free", "trial", "starter", "growth", "pro", "premium", "scale", "enterprise")
VOICE_MINUTES = {"pro": 300, "premium": 1000}


def upgrade() -> None:
    for plan_id in ALL_PLANS:
        for key in NEW_FEATURES:
            value = "true" if plan_id in ON_PLANS else "false"
            op.execute(
                "UPDATE plans SET features = (features::jsonb || jsonb_build_object('%s', %s::boolean))::json "
                "WHERE id = '%s' AND NOT (features::jsonb ? '%s')" % (key, value, plan_id, key)
            )
        op.execute(
            "UPDATE plans SET quotas = (quotas::jsonb || jsonb_build_object('voice_minutes_per_month', %d))::json "
            "WHERE id = '%s' AND NOT (quotas::jsonb ? 'voice_minutes_per_month')" % (VOICE_MINUTES.get(plan_id, 0), plan_id)
        )

    op.add_column("messages", sa.Column("transcript", sa.Text(), nullable=True))
    op.add_column("messages", sa.Column("transcript_lang", sa.String(16), nullable=True))

    op.create_table(
        "coach_reports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("week_start", sa.Date(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("tenant_id", "week_start", name="uq_coach_reports_tenant_week"),
    )
    op.create_index("ix_coach_reports_tenant_id", "coach_reports", ["tenant_id"])

    op.create_table(
        "coach_suggestions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("coach_reports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),  # draft | accepted | dismissed
        sa.Column("decided_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_coach_suggestions_tenant_id", "coach_suggestions", ["tenant_id"])
    op.create_index("ix_coach_suggestions_report_id", "coach_suggestions", ["report_id"])


def downgrade() -> None:
    op.drop_index("ix_coach_suggestions_report_id", table_name="coach_suggestions")
    op.drop_index("ix_coach_suggestions_tenant_id", table_name="coach_suggestions")
    op.drop_table("coach_suggestions")
    op.drop_index("ix_coach_reports_tenant_id", table_name="coach_reports")
    op.drop_table("coach_reports")
    op.drop_column("messages", "transcript_lang")
    op.drop_column("messages", "transcript")
    op.execute("UPDATE plans SET quotas = (quotas::jsonb - 'voice_minutes_per_month')::json")
    op.execute("UPDATE plans SET features = (features::jsonb - 'voice_notes' - 'review_engine' - 'ai_coach')::json")
