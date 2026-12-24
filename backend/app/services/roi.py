"""ROI: what TalkForGrow did for a workspace, computed from data the app already stores (no separate metrics store).

Every query filters on tenant_id. Amounts are in paise (the minor unit), like everywhere else in the backend. Replies counted as
"AI" are outbound messages with sender_type "ai"; "team" replies are sender_type "agent". The hours-saved figure is an estimate:
AI replies x the workspace's minutes-per-reply setting (default 2). The UI labels it as an estimate.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.billing import PaymentLink
from app.models.broadcast import Broadcast, BroadcastRecipient
from app.models.contact import Contact
from app.models.conversation import Conversation, Message
from app.models.pipeline import Deal
from app.models.tenant import Tenant
from app.services import team_hub

UNATTRIBUTED = "unattributed"
SOURCE_LABELS = {"inbox": "Inbox", "broadcast": "Broadcast", "automation": "Automation", "followup": "Follow-up", "ai_agent": "AI agent", "manual": "Manual", UNATTRIBUTED: "Unattributed"}
DEFAULT_MINUTES_PER_REPLY = 2.0
MIN_MINUTES_PER_REPLY, MAX_MINUTES_PER_REPLY = 0.5, 30.0
MAX_RANGE_DAYS = 366
WAITING_WINDOW = timedelta(hours=24)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def minutes_per_reply(tenant: Tenant) -> float:
    raw = ((tenant.settings or {}).get("roi") or {}).get("minutes_per_reply", DEFAULT_MINUTES_PER_REPLY)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = DEFAULT_MINUTES_PER_REPLY
    return max(MIN_MINUTES_PER_REPLY, min(value, MAX_MINUTES_PER_REPLY))


def range_bounds(tz: ZoneInfo, start_day: date, end_day: date) -> tuple[datetime, datetime]:
    """[start, end) in UTC for whole local days, both ends inclusive of their day."""
    start = datetime.combine(start_day, time(0), tzinfo=tz)
    end = datetime.combine(end_day + timedelta(days=1), time(0), tzinfo=tz)
    return start, end


# ---- building blocks (each one tenant-scoped; the briefing and the ROI page both use them) -------------------------------

async def conversations_with_inbound(db: AsyncSession, t: uuid.UUID, s: datetime, e: datetime) -> int:
    return (await db.execute(select(func.count(func.distinct(Message.conversation_id))).where(
        Message.tenant_id == t, Message.direction == "in", Message.created_at >= s, Message.created_at < e))).scalar_one()


async def new_leads(db: AsyncSession, t: uuid.UUID, s: datetime, e: datetime) -> int:
    return (await db.execute(select(func.count()).where(Contact.tenant_id == t, Contact.created_at >= s, Contact.created_at < e))).scalar_one()


async def hot_leads(db: AsyncSession, t: uuid.UUID, s: datetime, e: datetime) -> int:
    return (await db.execute(select(func.count()).where(Contact.tenant_id == t, Contact.lead_score == "hot",
                                                        Contact.lead_scored_at >= s, Contact.lead_scored_at < e))).scalar_one()


async def reply_split(db: AsyncSession, t: uuid.UUID, s: datetime, e: datetime) -> dict[str, int]:
    rows = (await db.execute(select(Message.sender_type, func.count()).where(
        Message.tenant_id == t, Message.direction == "out", Message.is_internal.is_(False), Message.status != "failed",
        Message.sender_type.in_(("ai", "agent")), Message.created_at >= s, Message.created_at < e).group_by(Message.sender_type))).all()
    counts = {k: int(v) for k, v in rows}
    return {"ai": counts.get("ai", 0), "human": counts.get("agent", 0)}


async def conversations_handled_by_team(db: AsyncSession, t: uuid.UUID, s: datetime, e: datetime) -> int:
    return (await db.execute(select(func.count(func.distinct(Message.conversation_id))).where(
        Message.tenant_id == t, Message.direction == "out", Message.is_internal.is_(False), Message.sender_type == "agent",
        Message.created_at >= s, Message.created_at < e))).scalar_one()


async def broadcast_recipient_totals(db: AsyncSession, t: uuid.UUID, s: datetime, e: datetime) -> dict[str, int]:
    """Recipient events that happened in the range (a message sent before the range but read inside it counts as read here)."""
    r = BroadcastRecipient
    row = (await db.execute(select(
        func.count().filter(r.sent_at >= s, r.sent_at < e),
        func.count().filter(r.delivered_at >= s, r.delivered_at < e),
        func.count().filter(r.read_at >= s, r.read_at < e),
    ).where(r.tenant_id == t))).one()
    return {"sent": int(row[0]), "delivered": int(row[1]), "read": int(row[2])}


async def payment_totals(db: AsyncSession, t: uuid.UUID, s: datetime, e: datetime) -> dict:
    p = PaymentLink
    created = (await db.execute(select(func.count()).where(p.tenant_id == t, p.created_at >= s, p.created_at < e))).scalar_one()
    paid = (await db.execute(select(func.count(), func.coalesce(func.sum(p.amount), 0)).where(
        p.tenant_id == t, p.status == "paid", p.paid_at >= s, p.paid_at < e))).one()
    src = func.coalesce(p.source, UNATTRIBUTED)
    by_source = (await db.execute(select(src, func.count(), func.coalesce(func.sum(p.amount), 0)).where(
        p.tenant_id == t, p.status == "paid", p.paid_at >= s, p.paid_at < e).group_by(src).order_by(func.sum(p.amount).desc()))).all()
    return {
        "links_created": int(created),
        "links_paid": int(paid[0]),
        "paid_amount": int(paid[1]),  # paise
        "by_source": [{"source": k, "label": SOURCE_LABELS.get(k, k.title()), "count": int(n), "amount": int(a)} for k, n, a in by_source],
    }


async def deal_totals(db: AsyncSession, t: uuid.UUID, s: datetime, e: datetime) -> dict:
    d = Deal
    created = (await db.execute(select(func.count()).where(d.tenant_id == t, d.created_at >= s, d.created_at < e))).scalar_one()
    won = (await db.execute(select(func.count(), func.coalesce(func.sum(d.value), 0)).where(
        d.tenant_id == t, d.status == "won", d.closed_at >= s, d.closed_at < e))).one()
    return {"created": int(created), "won": int(won[0]), "won_value": int(won[1])}


async def broadcast_results(db: AsyncSession, t: uuid.UUID, s: datetime, e: datetime) -> list[dict]:
    """Campaigns started in the range. Delivery figures are the campaign's own totals; the ₹ is paid links tagged with that broadcast."""
    bc = (await db.execute(select(Broadcast).where(Broadcast.tenant_id == t, Broadcast.status != "draft", Broadcast.created_at >= s,
                                                   Broadcast.created_at < e).order_by(Broadcast.created_at.desc()).limit(100))).scalars().all()
    if not bc:
        return []
    ids = [b.id for b in bc]
    p = PaymentLink
    paid = {bid: (int(n), int(a)) for bid, n, a in (await db.execute(select(p.broadcast_id, func.count(), func.coalesce(func.sum(p.amount), 0)).where(
        p.tenant_id == t, p.status == "paid", p.broadcast_id.in_(ids)).group_by(p.broadcast_id))).all()}
    return [{"id": str(b.id), "name": b.name, "status": b.status, "created_at": b.created_at.isoformat(), "recipients": b.total_recipients,
             "sent": b.sent, "delivered": b.delivered, "read": b.read, "replied": b.replied, "failed": b.failed,
             "links_paid": paid.get(b.id, (0, 0))[0], "paid_amount": paid.get(b.id, (0, 0))[1]} for b in bc]


async def waiting_contacts(db: AsyncSession, t: uuid.UUID, now: datetime, limit: int = 3) -> list[Contact]:
    """Open chats whose last customer message is still inside the 24-hour window and has no reply after it, longest-waiting first."""
    answered = select(Message.id).where(Message.conversation_id == Conversation.id, Message.direction == "out", Message.is_internal.is_(False),
                                        Message.created_at >= Conversation.last_inbound_at).exists()
    q = (select(Contact).join(Conversation, Conversation.contact_id == Contact.id).where(
        Conversation.tenant_id == t, Conversation.status == "open", Conversation.last_inbound_at.is_not(None),
        Conversation.last_inbound_at > now - WAITING_WINDOW, ~answered)
        .order_by(Conversation.last_inbound_at.asc()).limit(limit))
    return list((await db.execute(q)).scalars())


# ---- the report -----------------------------------------------------------------------------------------------------------

async def summary(db: AsyncSession, tenant: Tenant, start_day: date, end_day: date) -> dict:
    """Everything the ROI page and the owner briefing show, for whole local days [start_day, end_day]."""
    t = tenant.id
    tz = team_hub.tenant_tz(tenant)
    s, e = range_bounds(tz, start_day, end_day)

    conversations = await conversations_with_inbound(db, t, s, e)
    leads = await new_leads(db, t, s, e)
    hot = await hot_leads(db, t, s, e)
    replies = await reply_split(db, t, s, e)
    team_convs = await conversations_handled_by_team(db, t, s, e)
    broadcasts = await broadcast_recipient_totals(db, t, s, e)
    payments = await payment_totals(db, t, s, e)
    deals = await deal_totals(db, t, s, e)
    mpr = minutes_per_reply(tenant)

    handoff_rate = round(100 * min(team_convs, conversations) / conversations, 1) if conversations else None
    out = {
        "from": start_day.isoformat(), "to": end_day.isoformat(), "timezone": str(tz),
        "funnel": [
            {"stage": "Conversations", "count": conversations},
            {"stage": "New contacts", "count": leads},
            {"stage": "Deals created", "count": deals["created"]},
            {"stage": "Deals won", "count": deals["won"]},
            {"stage": "Payments paid", "count": payments["links_paid"]},
        ],
        "conversations": conversations,
        "leads": leads,
        "hot_leads": hot,
        "revenue": {"collected": payments["paid_amount"], "by_source": payments["by_source"], "links_created": payments["links_created"],
                    "links_paid": payments["links_paid"], "deals_won": deals["won"], "deals_won_value": deals["won_value"]},
        "ai_impact": {"ai_replies": replies["ai"], "team_replies": replies["human"], "conversations_handed_to_team": team_convs,
                      "handoff_rate": handoff_rate, "minutes_per_reply": mpr, "hours_saved_estimate": round(replies["ai"] * mpr / 60, 1)},
        "broadcasts": broadcasts,
        "payments": payments,
        "deals": deals,
    }
    # Phase 3A: only for workspaces with the revenue autopilot feature. Other plans' ROI response is unchanged.
    from app.services import entitlements
    from app.services.revenue_autopilot import FEATURE as AUTOPILOT_FEATURE
    if await entitlements.has_feature(db, tenant, AUTOPILOT_FEATURE):
        out["autopilot"] = await autopilot_section(db, t, s, e)
    return out


async def autopilot_section(db: AsyncSession, t: uuid.UUID, s: datetime, e: datetime) -> dict:
    """Recovered by autopilot, per play: sends, replies, paid and the rupees recovered, for sends made in [s, e)."""
    from app.models.autopilot import AutopilotSend
    from app.services.revenue_autopilot import plays as _plays
    rows = (await db.execute(select(
        AutopilotSend.play_key,
        func.count(AutopilotSend.id),
        func.count(AutopilotSend.id).filter(AutopilotSend.outcome.in_(("replied", "paid"))),
        func.count(AutopilotSend.id).filter(AutopilotSend.outcome == "paid"),
        func.coalesce(func.sum(AutopilotSend.recovered_amount), 0),
    ).where(AutopilotSend.tenant_id == t, AutopilotSend.sent_at >= s, AutopilotSend.sent_at < e,
            AutopilotSend.outcome.in_(("queued", "sent", "delivered", "read", "replied", "paid")))
     .group_by(AutopilotSend.play_key))).all()
    from app.services.revenue_autopilot import FEATURE as _revenue_feature  # Phase 3B: review_request is reported on its own card, not here
    by_play = {key: {"key": key, "title": spec.title, "sends": 0, "replies": 0, "paid": 0, "recovered_paise": 0}
               for key, spec in _plays.PLAYS.items() if spec.feature == _revenue_feature}
    for key, sends, replies, paid, recovered in rows:
        by_play[key].update(sends=sends, replies=replies, paid=paid, recovered_paise=int(recovered))
    return {"recovered_paise": sum(v["recovered_paise"] for v in by_play.values()), "sends": sum(v["sends"] for v in by_play.values()),
            "by_play": list(by_play.values())}


def window_for(tenant: Tenant, now: datetime) -> tuple[date, date]:
    """Default range for the page: the last 30 local days including today."""
    today = now.astimezone(team_hub.tenant_tz(tenant)).date()
    return today - timedelta(days=29), today
