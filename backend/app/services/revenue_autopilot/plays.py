"""The four plays, as data plus one audience query each. Every query is tenant-scoped and bounded (LIMIT rows).

A play says: which template category it needs, which fields fill the template's variables, its frequency rule, and where its
₹ estimate comes from. The send rules themselves (opt-in, quiet hours, caps, budget, the 72h gap) live in engine.py, so every
play goes through the same checks. See docs/PHASE3A_REVENUE_AUTOPILOT.md.
"""

from __future__ import annotations

import statistics
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.billing import PaymentLink
from app.models.commerce import Order
from app.models.contact import Contact
from app.models.conversation import Conversation
from app.models.pipeline import Deal, PipelineStage
from app.models.tenant import Tenant
from app.services import commerce_guard, review_engine, team_hub
from app.services.ai import guards

LIMIT = 500          # rows any audience query may return (bounded so a scan stays cheap)
EARLY_STAGE_MAX_PROBABILITY = 50


@dataclass(frozen=True)
class PlaySpec:
    key: str
    title: str
    category: str                       # the template category this play needs: UTILITY or MARKETING (never mixed)
    variables: tuple[str, ...]          # what fills {{1}}, {{2}}, ... in order (csv fields of the candidate row)
    defaults: dict = field(default_factory=dict)
    freq_kind: str = "contact"          # "contact": per-contact window cap. "ref": per referenced item (link, deal, renewal date)
    freq_max: int = 1
    freq_window_days: int = 30          # used when freq_kind == "contact"
    freq_spacing_hours: int = 0         # used when freq_kind == "ref": minimum gap between two sends for the same item
    description: str = ""
    feature: str = "revenue_autopilot"  # the plan feature this play needs (Phase 3B: review_request needs review_engine)
    tool: str = "run_play"              # the executor tool that runs it (review_request has its own: run_review_request)


PLAYS: dict[str, PlaySpec] = {
    # Phase 3B. Same framework as the other plays: standing authorization, first-batch review, caps, quiet hours and the 72h contact gap.
    "review_request": PlaySpec(
        key="review_request", title="Review request", category="MARKETING", variables=("first_name", "review_link"),
        defaults={"after_hours": 24}, freq_kind="contact", freq_max=1, freq_window_days=90,
        feature="review_engine", tool="run_review_request",
        description="Asks every customer who paid, or whose deal was won, for a Google review with your review link. At most once per customer every 90 days.",
    ),
    "payment_recovery": PlaySpec(
        key="payment_recovery", title="Payment recovery", category="UTILITY", variables=("first_name", "amount", "link"),
        defaults={"after_hours": 24}, freq_kind="ref", freq_max=2, freq_spacing_hours=48,
        description="Reminds a customer about an unpaid payment link, at most twice per link and 48 hours apart.",
    ),
    "lead_followup": PlaySpec(
        key="lead_followup", title="Lead follow-up", category="MARKETING", variables=("first_name", "offer"),
        defaults={"quiet_hours": 4, "deal_idle_days": 3}, freq_kind="contact", freq_max=2, freq_window_days=14,
        description="Follows up with a lead who went quiet for 4 hours after a reply, or an early deal with no activity. The first follow-up inside the 24h window is written by the AI agent; if the lead is still quiet once the window has closed, the next follow-up is an approved marketing template.",
    ),
    "win_back": PlaySpec(
        key="win_back", title="Win-back", category="MARKETING", variables=("first_name", "offer"),
        defaults={"lapsed_days": 60, "offer_text": ""}, freq_kind="contact", freq_max=1, freq_window_days=30,
        description="Invites back a customer who has paid before but has been quiet for a while. An approved marketing template, with an optional offer you write.",
    ),
    "renewal_reminder": PlaySpec(
        key="renewal_reminder", title="Renewal reminder", category="UTILITY", variables=("first_name", "renewal_date"),
        defaults={"date_field": "membership_expiry", "cycle_days": 0, "within_days": 3}, freq_kind="ref", freq_max=1,
        description="Reminds a customer before a renewal date, once per cycle. The date comes from a contact field you choose, or from the last paid date plus a cycle length.",
    ),
}

# Labelled estimates per message, in paise. Meta bills by category and country; edit these when Meta's rates change.
COST_PAISE = {"MARKETING": 80, "UTILITY": 15, "IN_WINDOW": 0}


@dataclass
class Candidate:
    contact: Contact
    ref_type: str           # payment_link | deal | contact | renewal
    ref_id: str
    row: dict               # the fields the template variables are read from (first_name, amount, link, offer, renewal_date)
    amount: int | None = None   # paise, when the item has a value (payment link amount, deal value, last paid amount)
    conv_id: uuid.UUID | None = None


def first_name(raw: str | None) -> str:
    """A first name for a message. Phone-like or empty names give '' so the template fallback ('there') is used."""
    name = (raw or "").strip()
    if not name or name[0] in "+0123456789" or "@" in name:
        return ""
    return name.split()[0][:30]


def rupees(paise: int) -> str:
    return f"\u20b9{paise / 100:,.0f}"


def _tz(tenant: Tenant):
    return team_hub.tenant_tz(tenant)


async def last_paid_amounts(db: AsyncSession, tenant: Tenant, contact_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[datetime, int]]:
    """contact id -> (paid_at, amount) of that contact's most recent paid payment link."""
    if not contact_ids:
        return {}
    rows = (await db.execute(select(PaymentLink.contact_id, PaymentLink.paid_at, PaymentLink.amount).where(
        PaymentLink.tenant_id == tenant.id, PaymentLink.status == "paid", PaymentLink.contact_id.in_(contact_ids),
    ).order_by(PaymentLink.paid_at.desc()))).all()
    out: dict[uuid.UUID, tuple[datetime, int]] = {}
    for cid, paid_at, amount in rows:
        out.setdefault(cid, (paid_at, amount))
    return out


async def median_paid_paise(db: AsyncSession, tenant: Tenant, now: datetime) -> int | None:
    """Median paid payment-link amount over the last 180 days. Used for the win-back ₹ estimate (labelled)."""
    vals = (await db.execute(select(PaymentLink.amount).where(
        PaymentLink.tenant_id == tenant.id, PaymentLink.status == "paid", PaymentLink.paid_at >= now - timedelta(days=180),
    ))).scalars().all()
    return int(statistics.median(vals)) if vals else None


# ---- audiences ------------------------------------------------------------------------------------------------------------

async def _payment_recovery(db, tenant, settings, now) -> list[Candidate]:
    cutoff = now - timedelta(hours=int(settings["after_hours"]))
    rows = (await db.execute(select(PaymentLink, Contact).join(Contact, Contact.id == PaymentLink.contact_id).where(
        PaymentLink.tenant_id == tenant.id, PaymentLink.status.in_(("created", "open")), PaymentLink.created_at <= cutoff,
        Contact.tenant_id == tenant.id, Contact.opted_out.is_(False),
    ).order_by(PaymentLink.created_at).limit(LIMIT))).all()
    out = []
    health = await guards.is_health_workspace(db, tenant)  # Phase 3C: never remind about a medicine payment in a health workspace
    for link, contact in rows:
        if health and commerce_guard.matches_medicine(link.description):
            continue
        out.append(Candidate(contact, "payment_link", str(link.id), {"first_name": first_name(contact.name),
                             "amount": rupees(link.amount), "link": link.short_url}, amount=link.amount))
    return out


async def _lead_followup(db, tenant, settings, now) -> list[Candidate]:
    out: list[Candidate] = []
    quiet = now - timedelta(hours=int(settings["quiet_hours"]))
    convs = (await db.execute(select(Conversation, Contact).join(Contact, Contact.id == Conversation.contact_id).where(
        Conversation.tenant_id == tenant.id, Conversation.status == "open", Conversation.last_inbound_at.is_not(None),
        Conversation.last_message_at.is_not(None), Conversation.last_message_at > Conversation.last_inbound_at,
        Conversation.last_message_at <= quiet, Contact.tenant_id == tenant.id, Contact.opted_out.is_(False),
    ).order_by(Conversation.last_message_at).limit(LIMIT))).all()
    for conv, contact in convs:  # the business replied, then the customer went quiet
        out.append(Candidate(contact, "contact", str(contact.id), {"first_name": first_name(contact.name), "offer": ""}, conv_id=conv.id))
    idle = now - timedelta(days=int(settings["deal_idle_days"]))
    deals = (await db.execute(select(Deal, Contact).join(Contact, Contact.id == Deal.contact_id).join(PipelineStage, PipelineStage.id == Deal.stage_id).where(
        Deal.tenant_id == tenant.id, Deal.status == "open", PipelineStage.kind == "open", PipelineStage.probability <= EARLY_STAGE_MAX_PROBABILITY,
        Deal.updated_at <= idle, Contact.tenant_id == tenant.id, Contact.opted_out.is_(False),
    ).order_by(Deal.updated_at).limit(LIMIT))).all()
    for deal, contact in deals:  # an early-stage deal with no activity; Deal.updated_at is the activity proxy
        out.append(Candidate(contact, "deal", str(deal.id), {"first_name": first_name(contact.name), "offer": ""},
                             amount=int(deal.value) if deal.value else None))
    return out


async def _win_back(db, tenant, settings, now) -> list[Candidate]:
    lapsed = now - timedelta(days=int(settings["lapsed_days"]))
    last: dict[uuid.UUID, datetime] = {}
    for cid, t in (await db.execute(select(PaymentLink.contact_id, func.max(PaymentLink.paid_at)).where(
            PaymentLink.tenant_id == tenant.id, PaymentLink.status == "paid", PaymentLink.contact_id.is_not(None)).group_by(PaymentLink.contact_id))).all():
        if t:
            last[cid] = t
    for cid, t in (await db.execute(select(Order.contact_id, func.max(Order.created_at)).where(
            Order.tenant_id == tenant.id, Order.payment_status == "paid", Order.contact_id.is_not(None)).group_by(Order.contact_id))).all():
        if t and (cid not in last or t > last[cid]):
            last[cid] = t
    lapsed_ids = [cid for cid, t in last.items() if t <= lapsed][:LIMIT]
    if not lapsed_ids:
        return []
    contacts = (await db.execute(select(Contact).where(Contact.tenant_id == tenant.id, Contact.id.in_(lapsed_ids),
                                                       Contact.opted_out.is_(False)))).scalars().all()
    inbound = dict((await db.execute(select(Conversation.contact_id, func.max(Conversation.last_inbound_at)).where(
        Conversation.tenant_id == tenant.id, Conversation.contact_id.in_(lapsed_ids)).group_by(Conversation.contact_id))).all())
    out = []
    offer = str(settings.get("offer_text") or "").strip()
    for c in contacts:
        seen = inbound.get(c.id)
        if seen and seen > lapsed:  # they wrote to us recently, so they are not lapsed
            continue
        out.append(Candidate(c, "contact", str(c.id), {"first_name": first_name(c.name), "offer": offer}))
    return out


async def _renewal(db, tenant, settings, now) -> list[Candidate]:
    tz = _tz(tenant)
    today = now.astimezone(tz).date()
    horizon = today + timedelta(days=int(settings["within_days"]))
    out: list[Candidate] = []
    field_name = str(settings.get("date_field") or "").strip()
    if field_name:
        col = Contact.custom_fields[field_name].as_string()
        rows = (await db.execute(select(Contact, col).where(
            Contact.tenant_id == tenant.id, Contact.opted_out.is_(False), col.is_not(None),
            col >= today.isoformat(), col <= horizon.isoformat(),
        ).limit(LIMIT))).all()
        paid = await last_paid_amounts(db, tenant, [c.id for c, _ in rows])
        for contact, raw_date in rows:
            try:
                due = date.fromisoformat(str(raw_date)[:10])
            except ValueError:
                continue  # not a date: this contact is simply not in the audience
            out.append(Candidate(contact, "renewal", due.isoformat(), {"first_name": first_name(contact.name),
                                 "renewal_date": due.strftime("%d %b")}, amount=(paid.get(contact.id) or (None, None))[1]))
        return out
    cycle = int(settings.get("cycle_days") or 0)
    if cycle <= 0:
        return []
    last = (await db.execute(select(PaymentLink.contact_id, func.max(PaymentLink.paid_at)).where(
        PaymentLink.tenant_id == tenant.id, PaymentLink.status == "paid", PaymentLink.contact_id.is_not(None)).group_by(PaymentLink.contact_id))).all()
    paid_ids = [cid for cid, t in last if t and today <= (t.astimezone(tz).date() + timedelta(days=cycle)) <= horizon][:LIMIT]
    if not paid_ids:
        return []
    contacts = {c.id: c for c in (await db.execute(select(Contact).where(Contact.tenant_id == tenant.id, Contact.id.in_(paid_ids),
                                                                         Contact.opted_out.is_(False)))).scalars().all()}
    paid = await last_paid_amounts(db, tenant, paid_ids)
    for cid, t in last:
        if cid not in contacts or not t:
            continue
        due = t.astimezone(tz).date() + timedelta(days=cycle)
        if not (today <= due <= horizon):
            continue
        out.append(Candidate(contacts[cid], "renewal", due.isoformat(), {"first_name": first_name(contacts[cid].name),
                             "renewal_date": due.strftime("%d %b")}, amount=(paid.get(cid) or (None, None))[1]))
    return out


REVIEW_LOOKBACK_DAYS = 30  # only paid links and won deals from the last 30 days: switching the play on never mails the whole history


async def _review_request(db, tenant, settings, now) -> list[Candidate]:
    """Customers whose payment link was paid, or whose deal was marked won, at least `after_hours` ago. Everyone found gets the
    same message with the same review link: nothing here reads a rating or a reply (Google policy, see review_engine)."""
    cutoff = now - timedelta(hours=int(settings["after_hours"]))
    since = now - timedelta(days=REVIEW_LOOKBACK_DAYS)
    link = review_engine.review_url(tenant)
    paid = (await db.execute(select(PaymentLink, Contact).join(Contact, Contact.id == PaymentLink.contact_id).where(
        PaymentLink.tenant_id == tenant.id, PaymentLink.status == "paid", PaymentLink.paid_at.is_not(None),
        PaymentLink.paid_at <= cutoff, PaymentLink.paid_at > since, Contact.tenant_id == tenant.id, Contact.opted_out.is_(False),
    ).order_by(PaymentLink.paid_at).limit(LIMIT))).all()
    won = (await db.execute(select(Deal, Contact).join(Contact, Contact.id == Deal.contact_id).where(
        Deal.tenant_id == tenant.id, Deal.status == "won", Deal.closed_at.is_not(None),
        Deal.closed_at <= cutoff, Deal.closed_at > since, Contact.tenant_id == tenant.id, Contact.opted_out.is_(False),
    ).order_by(Deal.closed_at).limit(LIMIT))).all()
    out: list[Candidate] = []
    seen: set = set()
    for _, contact in [*paid, *won]:
        if contact.id in seen:
            continue
        seen.add(contact.id)
        out.append(Candidate(contact, "contact", str(contact.id), {"first_name": first_name(contact.name), "review_link": link}))
    return out


AUDIENCE = {"payment_recovery": _payment_recovery, "lead_followup": _lead_followup, "win_back": _win_back, "renewal_reminder": _renewal,
            "review_request": _review_request}


async def audience(db: AsyncSession, tenant: Tenant, key: str, settings: dict, now: datetime) -> list[Candidate]:
    """Tenant-scoped candidates for one play, before any send rule. Opt-in and frequency are applied by the engine."""
    merged = {**PLAYS[key].defaults, **(settings or {})}
    return await AUDIENCE[key](db, tenant, merged, now)


def window_days_label(key: str) -> str:
    spec = PLAYS[key]
    return f"{spec.freq_max} per {spec.freq_window_days} days" if spec.freq_kind == "contact" else (
        f"{spec.freq_max} per item, {spec.freq_spacing_hours}h apart" if spec.freq_spacing_hours else f"{spec.freq_max} per cycle")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)
