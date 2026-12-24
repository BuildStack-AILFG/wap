"""Review engine (Phase 3B Part 2): the owner's Google review link, the private-feedback rule and the Reviews card's numbers.

Google policy: every customer the play asks receives the same message with the same review link. Nothing in this module,
or in the play, reads a rating or a reply to decide who gets the link. tests/test_phase3b_reviews.py asserts that.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.models.autopilot import AutopilotSend
from app.models.conversation import Message
from app.models.tenant import Tenant

FEATURE = "review_engine"
SETTING = "review_engine"  # key inside tenants.settings
PRIVATE_PHRASE = "tell us privately"  # the offer in the template, and the words a customer sends to reply with it
PRIVATE_LABEL = "private-feedback"
SENT_WINDOW_DAYS = 30
PRIVATE_WINDOW_DAYS = 90

# Google's own review hosts. A link must be https and on one of these (or a subdomain of google.com).
ALLOWED_HOSTS = {"g.page", "google.com", "maps.app.goo.gl", "goo.gl", "search.google.com", "maps.google.com", "business.google.com"}

CLICKS_NOTE = ("Not shown: TalkForGrow does not track clicks on links inside WhatsApp template messages yet, "
               "so click counts are left out rather than guessed.")


def valid_review_url(url: str | None) -> bool:
    if not url or len(url) > 500:
        return False
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        return False
    return host in ALLOWED_HOSTS or host.endswith(".google.com")


def review_url(tenant: Tenant) -> str:
    return str(((tenant.settings or {}).get(SETTING) or {}).get("google_review_url") or "")


def set_review_url(tenant: Tenant, url: str) -> None:
    current = dict((tenant.settings or {}).get(SETTING) or {})
    tenant.settings = {**(tenant.settings or {}), SETTING: {**current, "google_review_url": url.strip()}}
    flag_modified(tenant, "settings")


def is_private_feedback(text: str | None) -> bool:
    """The customer chose the private option. Matched on the offer's own words, so a Google review never counts as private feedback."""
    return PRIVATE_PHRASE in (text or "").strip().lower()


async def stats(db: AsyncSession, tenant: Tenant, now: datetime) -> dict:
    sent = (await db.execute(select(func.count()).select_from(AutopilotSend).where(
        AutopilotSend.tenant_id == tenant.id, AutopilotSend.play_key == "review_request", AutopilotSend.outcome == "sent",
        AutopilotSend.sent_at >= now - timedelta(days=SENT_WINDOW_DAYS),
    ))).scalar_one()
    private = (await db.execute(select(func.count()).select_from(Message).where(
        Message.tenant_id == tenant.id, Message.direction == "in",
        Message.payload["private_feedback"].as_boolean().is_(True),
        Message.created_at >= now - timedelta(days=PRIVATE_WINDOW_DAYS),
    ))).scalar_one()
    return {
        "requests_sent_30d": int(sent),
        "private_feedback_90d": int(private),
        "link_clicks": None,
        "link_clicks_note": CLICKS_NOTE,
    }
