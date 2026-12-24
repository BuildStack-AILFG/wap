"""AI coach (Phase 3B): one weekly report per tenant and week, and the draft FAQ suggestions it contains.

Nothing in a suggestion reaches the knowledge base until an owner accepts it (through the tools executor).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class CoachReport(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "coach_reports"
    __table_args__ = (UniqueConstraint("tenant_id", "week_start", name="uq_coach_reports_tenant_week"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    week_start: Mapped[date] = mapped_column(Date, nullable=False)
    data: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)  # themes, counts, slow-reply stats, AI vs human share, ai_calls
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CoachSuggestion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "coach_suggestions"
    __table_args__ = (Index("ix_coach_suggestions_report_id", "report_id"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    report_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("coach_reports.id", ondelete="CASCADE"), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)  # {question, theme, count, title, content}
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")  # draft | accepted | dismissed
    decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
