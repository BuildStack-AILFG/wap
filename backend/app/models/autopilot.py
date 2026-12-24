"""Revenue autopilot (Phase 3A): plays, their standing authorizations, every autopilot send, and the opportunity snapshots.

Additive tables only. docs/PHASE3A_REVENUE_AUTOPILOT.md explains each field.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class AutopilotPlay(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One play per tenant and play key. The row id doubles as the standing authorization id."""

    __tablename__ = "autopilot_plays"
    __table_args__ = (UniqueConstraint("tenant_id", "play_key", name="uq_autopilot_plays_tenant_key"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    play_key: Mapped[str] = mapped_column(String(32), nullable=False)  # payment_recovery|lead_followup|win_back|renewal_reminder
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    settings: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)  # play-specific rules the owner may change (window hours, date field...)
    template_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("whatsapp_templates.id", ondelete="SET NULL"), nullable=True)

    # Standing authorization. status: none | active | paused | revoked | needs_reapproval
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="none")
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rules_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # template id + version, caps, budget, quiet hours, audience rules
    # First-batch review. none | pending | approved | rejected
    first_batch_status: Mapped[str] = mapped_column(String(16), nullable=False, default="none")
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AutopilotSend(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One row per autopilot decision: a message sent, a message that failed, or a skip with its reason."""

    __tablename__ = "autopilot_sends"
    __table_args__ = (
        Index("ix_autopilot_sends_tenant_contact_sent", "tenant_id", "contact_id", "sent_at"),
        Index("ix_autopilot_sends_tenant_play_sent", "tenant_id", "play_key", "sent_at"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    play_key: Mapped[str] = mapped_column(String(32), nullable=False)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True)
    ref_type: Mapped[str | None] = mapped_column(String(24), nullable=True)  # payment_link | deal | contact | renewal
    ref_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    authorization_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("autopilot_plays.id", ondelete="SET NULL"), nullable=True)
    message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("messages.id", ondelete="SET NULL"), nullable=True)
    template_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("whatsapp_templates.id", ondelete="SET NULL"), nullable=True)
    in_window: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cost_estimate: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # paise, labelled estimate
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)  # when the decision was made
    # sent | delivered | read | replied | paid | failed | skipped | queued
    outcome: Mapped[str] = mapped_column(String(16), nullable=False, default="sent")
    recovered_amount: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # paise
    skipped_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)


class AutopilotSnapshot(UUIDPrimaryKeyMixin, Base):
    """The latest "money on the table" scan for a tenant (written at most every 6 hours)."""

    __tablename__ = "autopilot_snapshots"

    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    data: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
