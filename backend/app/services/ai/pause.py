"""Phase 3C: the AI pauses after the owner replies.

When the owner or staff writes to a conversation (from the TalkForGrow inbox, or from the WhatsApp Business app on a coexistence
number), `conversation.ai_paused_until` is set to now + N hours (tenant setting `ai_pause_hours`, default 12). While it is in the
future the AI does not reply and the revenue autopilot skips that contact. It ends by itself when the time passes, or when the owner
taps "Resume AI" (`resume`). Rule-based custom replies and flows are not paused by this: they are not the AI.

Only owner/staff messages call `pause`. AI replies, autopilot sends and template sends from automation never do.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.models.conversation import Conversation
from app.models.tenant import Tenant

DEFAULT_HOURS = 12
MIN_HOURS, MAX_HOURS = 1, 168


def pause_hours(tenant: Tenant) -> int:
    raw = (tenant.settings or {}).get("ai_pause_hours", DEFAULT_HOURS)
    try:
        hours = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_HOURS
    return min(max(hours, MIN_HOURS), MAX_HOURS)


def is_paused(conv: Conversation, now: datetime | None = None) -> bool:
    until = conv.ai_paused_until
    if until is None:
        return False
    return until > (now or datetime.now(timezone.utc))


def pause(conv: Conversation, tenant: Tenant, now: datetime | None = None) -> None:
    """Called after an owner/staff message is sent or echoed. Extends the pause; never shortens it."""
    now = now or datetime.now(timezone.utc)
    until = now + timedelta(hours=pause_hours(tenant))
    if conv.ai_paused_until is None or conv.ai_paused_until < until:
        conv.ai_paused_until = until


def resume(conv: Conversation) -> None:
    conv.ai_paused_until = None
