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


PRIVATE_BUTTON_TEXT = "Tell us privately"  # the quick-reply button on the review template (the text Meta returns on a tap)
DRAFT_KEY = "draft_template_id"  # the last review template drafted for this workspace, inside tenants.settings[SETTING]
REVIEW_TEMPLATE_NAME = "review_request"
REVIEW_TEMPLATE_BODY = (
    "Hi {{1}}, thank you for choosing us! If you have a minute, please leave us a Google review: {{2}}\n\n"
    "Want to tell us something privately instead? Tap \"Tell us privately\" and a person will reply."
)
REVIEW_TEMPLATE_EXAMPLES = ["Asha", "https://g.page/r/example/review"]


async def draft_template(db: AsyncSession, tenant: Tenant):
    """A DRAFT review_request template (MARKETING): the link variable, and the "Tell us privately" quick reply. Nothing is submitted
    to Meta here; the owner submits it from Templates, and the play starts only once the template is approved."""
    from app.models.template import WhatsAppTemplate
    from app.services import quotas, template_autopilot
    from app.services.whatsapp.templates import validate_template

    buttons = [{"type": "quick_reply", "text": PRIVATE_BUTTON_TEXT}]
    name = await template_autopilot.unique_name(db, tenant.id, "en", REVIEW_TEMPLATE_NAME)
    validate_template(name=name, category="MARKETING", body=REVIEW_TEMPLATE_BODY, header_type="none", header_text=None, footer=None,
                      buttons=buttons, body_examples=REVIEW_TEMPLATE_EXAMPLES, header_example=None)
    await quotas.enforce_template_create(db, tenant.id)
    row = WhatsAppTemplate(tenant_id=tenant.id, name=name, language="en", category="MARKETING", body=REVIEW_TEMPLATE_BODY,
                           header_type="none", footer=None, buttons=buttons, body_examples=REVIEW_TEMPLATE_EXAMPLES, components=[], status="draft")
    db.add(row)
    await db.flush()
    current = dict((tenant.settings or {}).get(SETTING) or {})
    tenant.settings = {**(tenant.settings or {}), SETTING: {**current, DRAFT_KEY: str(row.id)}}
    flag_modified(tenant, "settings")
    return row


def review_url(tenant: Tenant) -> str:
    return str(((tenant.settings or {}).get(SETTING) or {}).get("google_review_url") or "")


def set_review_url(tenant: Tenant, url: str) -> None:
    current = dict((tenant.settings or {}).get(SETTING) or {})
    tenant.settings = {**(tenant.settings or {}), SETTING: {**current, "google_review_url": url.strip()}}
    flag_modified(tenant, "settings")


def is_private_feedback(text: str | None) -> bool:
    """The customer chose the private option. Matched on the offer's own words, so a Google review never counts as private feedback."""
    return PRIVATE_PHRASE in (text or "").strip().lower()


def _norm(value: object) -> str:
    return " ".join(str(value or "").split()).strip().lower()


def is_private_reply(msg) -> bool:
    """Primary: the customer tapped the review template's "Tell us privately" quick reply. Meta sends the tap as a button message whose
    payload carries the button's id or label. Fallback: a typed text containing the phrase (a customer who types instead of tapping).
    A button tap with any other payload is not private feedback, and neither is a text without the phrase."""
    if msg.type == "button":
        payload = msg.payload or {}
        return _norm(payload.get("reply_id")) == PRIVATE_PHRASE or _norm(payload.get("reply_title")) == PRIVATE_PHRASE
    if msg.type == "text":
        return is_private_feedback(msg.body)
    return False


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
