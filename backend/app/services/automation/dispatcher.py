"""
Decides what (if anything) automation does when a contact messages the business. Order matters:

  0. end the contact's follow-up sequences (they replied)
  1. opt-out / opt-in keyword confirmation
  2. a flow run that is waiting for this reply
  3. (human took over? -> stop; automation never talks over an agent)
  4. welcome message (first ever message) and away message (outside business hours)
  5. keyword flows -> "any message" flows
  6. custom replies (exact -> contains -> any)
  7. AI intent match against custom replies
  8. AI agent
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.db import session as db_session
from app.models.automation_execution import AutomationExecution
from app.models.automation_flow import AutomationFlow
from app.models.contact import Contact
from app.models.conversation import Conversation, Message
from app.models.custom_reply import CustomReply
from app.models.tenant import Tenant
from app.models.whatsapp_account import WhatsAppAccount
from app.services import assignment, commerce, entitlements, followups, outbound_webhooks, review_engine, team_hub, templating, voice
from app.services.ai import agent as ai_agent
from app.services.ai import guards
from app.services.ai import pause as ai_pause
from app.services.automation import flow_engine
from app.services.whatsapp import messaging

log = logging.getLogger(__name__)

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
AWAY_COOLDOWN = timedelta(hours=12)
TEXT_TYPES = {"text", "interactive", "button"}
_pause = asyncio.sleep  # tests swap this out so the AI's human-like delay doesn't slow them down


def is_open_now(settings: dict, now: datetime | None = None) -> bool:
    """Business hours from tenant.settings['business_hours']. Unconfigured = always open (so no away message is ever sent)."""
    cfg = (settings or {}).get("business_hours") or {}
    days = cfg.get("days")
    if not days:
        return True
    try:
        tz = ZoneInfo(cfg.get("timezone") or "UTC")
    except Exception:  # noqa: BLE001 — unknown tz name
        tz = ZoneInfo("UTC")
    local = (now or datetime.now(timezone.utc)).astimezone(tz)
    day = days.get(DAYS[local.weekday()]) or {}
    if not day.get("enabled"):
        return False
    hhmm = local.strftime("%H:%M")
    return (day.get("start") or "00:00") <= hhmm < (day.get("end") or "23:59")


def _keywords(trigger: str) -> list[str]:
    return [k.strip().lower() for k in trigger.replace("\n", ",").split(",") if k.strip()]


def _text_matches(keywords: list[str], text: str, mode: str) -> bool:
    text = text.strip().lower()
    if mode == "exact":
        return text in keywords
    if mode == "any":
        return True
    return any(k in text for k in keywords)


async def dispatch_inbound(message_id: uuid.UUID) -> None:
    """Entry point from the webhook background task — owns its own DB session and never raises."""
    try:
        async with db_session.async_session_factory() as db:
            msg = await db.get(Message, message_id)
            if msg is None:
                return
            conv = await db.get(Conversation, msg.conversation_id)
            contact = await db.get(Contact, conv.contact_id)
            account = await db.get(WhatsAppAccount, conv.account_id)
            tenant = await db.get(Tenant, conv.tenant_id)
            if None in (conv, contact, account, tenant) or account.status == "disconnected":
                return
            await run(db, tenant, account, conv, contact, msg)
    except Exception:  # noqa: BLE001
        log.exception("automation dispatch failed for message %s", message_id)


async def _bot_text(db: AsyncSession, account, conv, contact, text: str, marker: str, ctx: dict | None = None) -> Message | None:
    try:
        return await messaging.send_message(db, account, conv, contact, kind="text", text=templating.render(text, contact, ctx), sender_type="bot",
                                            extra_payload={"auto": marker}, strict=False)
    except messaging.SendBlocked as exc:
        log.info("auto reply '%s' blocked: %s", marker, exc.message)
        return None


async def _recent_auto(db: AsyncSession, conv: Conversation, marker: str, within: timedelta) -> bool:
    row = (await db.execute(select(Message.id).where(
        Message.conversation_id == conv.id, Message.direction == "out", Message.payload["auto"].as_string() == marker,
        Message.created_at > datetime.now(timezone.utc) - within).limit(1))).first()
    return row is not None


async def run(db: AsyncSession, tenant: Tenant, account: WhatsAppAccount, conv: Conversation, contact: Contact, msg: Message) -> str:
    """Returns which stage handled the message (useful for tests/logging)."""
    settings = tenant.settings or {}
    text = (msg.body or "").strip()

    # 0 — they wrote back: end any follow-up sequence waiting on them (a reaction isn't a reply)
    if msg.type != "reaction" and await followups.on_inbound(db, contact, opted_out=bool((msg.payload or {}).get("opt_out"))):
        await db.commit()

    # 1 — opt-out / opt-in acknowledgements
    if (msg.payload or {}).get("opt_out"):
        await _bot_text(db, account, conv, contact, "You've been unsubscribed and won't receive marketing messages from us. Reply START to subscribe again.", "optout")
        return "opt_out"
    if (msg.payload or {}).get("opt_in"):
        await _bot_text(db, account, conv, contact, "Welcome back! You're subscribed again.", "optin")
        return "opt_in"

    # 1a — a team member writing to the business number: their Team Hub assistant answers, not the customer bot
    if await team_hub.handle_inbound(db, tenant, account, conv, contact, msg):
        return "team_hub"

    # 1b — WhatsApp Commerce: a cart sent from the catalog becomes an order; replies move the Checkout Bot along
    if msg.type == "order":
        await commerce.handle_order_message(db, account, conv, contact, msg)
        return "order"
    checkout = await commerce.active_checkout(db, contact.id)
    if checkout is not None and await commerce.advance_checkout(db, account, conv, contact, checkout, msg):
        return "checkout"

    # 1c — voice notes (Phase 3B): a transcript stands in for the customer's text from here on; refusals are answered and stop here
    voice_stage = await voice.handle_inbound(db, tenant, account, conv, contact, msg)
    if voice_stage in voice.REFUSALS:
        return voice_stage
    if msg.transcript:
        text = msg.transcript.strip()

    # 1d — review engine (Phase 3B): "Tell us privately" is private feedback for a person. Nothing automatic answers it, the AI included.
    if msg.type in ("text", "button") and review_engine.is_private_reply(msg) and await entitlements.has_feature(db, tenant, review_engine.FEATURE):
        return await _private_feedback(db, tenant, conv, contact, msg)

    # 2 — resume a waiting flow. A question typed where a button tap was expected isn't an answer: the flow keeps waiting
    # and the message falls through to custom replies / the AI agent below (but never starts a second flow).
    waiting = (await db.execute(select(AutomationExecution).where(
        AutomationExecution.contact_id == contact.id, AutomationExecution.status == "waiting", AutomationExecution.waiting_for == "reply"
    ).order_by(AutomationExecution.created_at.desc()).limit(1))).scalar_one_or_none()
    if waiting is not None and await flow_engine.resume_on_reply(db, waiting, msg):
        return "flow_resumed"
    mid_flow = waiting is not None

    # 3 — a human owns this conversation
    if conv.inbox_status == "intervened":
        return "human"

    inbound_count = (await db.execute(select(func.count()).select_from(Message).where(Message.conversation_id == conv.id, Message.direction == "in", Message.type != "reaction"))).scalar_one()
    is_first = inbound_count == 1

    # 4 — welcome / away
    auto = settings.get("auto_replies") or {}
    if is_first and (auto.get("welcome") or {}).get("enabled") and (auto["welcome"].get("message") or "").strip():
        await _bot_text(db, account, conv, contact, auto["welcome"]["message"], "welcome")
    if (auto.get("away") or {}).get("enabled") and (auto["away"].get("message") or "").strip() and not is_open_now(settings):
        if not await _recent_auto(db, conv, "away", AWAY_COOLDOWN):
            await _bot_text(db, account, conv, contact, auto["away"]["message"], "away")

    # 5 — flows
    flows = [] if mid_flow else (await db.execute(select(AutomationFlow).where(AutomationFlow.tenant_id == tenant.id, AutomationFlow.status == "published"))).scalars().all()
    if await _try_flows(db, flows, conv, contact, msg, text, is_first):
        return "flow"

    # 6 — custom replies
    if settings.get("custom_replies_enabled", True) and text:
        replies = list((await db.execute(select(CustomReply).where(CustomReply.tenant_id == tenant.id, CustomReply.enabled.is_(True))
                                         .order_by(CustomReply.priority.desc(), CustomReply.created_at))).scalars())
        hit = None
        for mode in ("exact", "contains", "any"):
            hit = next((r for r in replies if r.match_type == mode and _text_matches(_keywords(r.trigger), text, mode)), None)
            if hit:
                break
        if hit is None and settings.get("intent_matching_enabled") and replies and await entitlements.has_feature(db, tenant, "ai_agent"):
            hit = await _intent_match(db, tenant, replies, text)
        if hit is not None:
            await _apply_reply(db, tenant, account, conv, contact, hit)
            return "custom_reply"

    # 7/8 — AI agent. Phase 3C: an owner reply pauses it for a while (app/services/ai/pause.py); rule-based replies above still ran.
    if ai_pause.is_paused(conv):
        return "ai_paused"
    ai_cfg = ai_agent.get_config(tenant)
    if ai_cfg["enabled"] and (msg.type in TEXT_TYPES or msg.transcript) and text:
        if not await entitlements.has_feature(db, tenant, "ai_agent"):  # Free plan: skip quietly, even with the workspace's own key
            log.info("AI agent skipped: not included in the tenant's plan (tenant=%s)", tenant.id)
            return "none"
        return await _ai_reply(db, tenant, account, conv, contact, text, msg)
    return "none"


async def _private_feedback(db, tenant, conv: Conversation, contact: Contact, msg: Message) -> str:
    """Log the feedback, hand the conversation to the team (the existing handoff), and send nothing automatic."""
    msg.payload = {**(msg.payload or {}), "private_feedback": True}
    flag_modified(msg, "payload")
    conv.labels = sorted({*(conv.labels or []), review_engine.PRIVATE_LABEL, "needs-human"})
    conv.inbox_status = "intervened"  # a person owns this conversation from now on, as after an owner reply
    await assignment.assign_new(db, tenant, conv)
    await db.commit()
    await outbound_webhooks.emit(tenant.id, "private_feedback_received", {"conversation_id": str(conv.id), "message_id": str(msg.id)})
    return "private_feedback"


async def _try_flows(db: AsyncSession, flows: list[AutomationFlow], conv: Conversation, contact: Contact, msg: Message, text: str, is_first: bool) -> bool:
    def start_data(f: AutomationFlow) -> dict:
        node = next((n for n in (f.published_snapshot or {}).get("nodes", []) if n.get("type") == "start"), None)
        return (node or {}).get("data") or {}

    ordered = sorted(flows, key=lambda f: {"keyword": 0, "campaign_reply": 1, "contact_created": 2, "incoming_message": 3}.get(f.trigger_type, 9))
    for f in ordered:
        d = start_data(f)
        if d.get("account_id") and str(d["account_id"]) != str(conv.account_id):
            continue  # flow is limited to one of the workspace's WhatsApp numbers
        if f.trigger_type == "keyword":
            hit = bool(text) and _text_matches([k.lower() for k in d.get("keywords", [])], text, d.get("match", "contains"))
        elif f.trigger_type == "contact_created":
            hit = is_first
        elif f.trigger_type == "incoming_message":
            hit = True
        elif f.trigger_type == "campaign_reply":
            hit = await _recently_broadcast(db, contact)
        else:
            hit = False
        if not hit:
            continue
        if f.trigger_type in {"incoming_message", "contact_created"} and await _other_flow_recently(db, f, contact):
            continue  # the contact just went through another flow: the AI agent / team carries on, no catch-all restart
        if d.get("once_per_contact"):  # e.g. a welcome/qualification flow: after it, the AI agent and your team take over
            ran = (await db.execute(select(AutomationExecution.id).where(AutomationExecution.flow_id == f.id, AutomationExecution.contact_id == contact.id).limit(1))).first()
            if ran:
                continue
        cooldown = float(d.get("cooldown_hours", 24 if f.trigger_type in {"incoming_message", "contact_created"} else 0))
        if cooldown:
            recent = (await db.execute(select(AutomationExecution.id).where(
                AutomationExecution.flow_id == f.id, AutomationExecution.contact_id == contact.id,
                AutomationExecution.created_at > datetime.now(timezone.utc) - timedelta(hours=cooldown)).limit(1))).first()
            if recent:
                continue
        started = await flow_engine.start_flow(db, f, contact, conv, context={"trigger_text": text})
        if started is not None:
            return True
    return False


async def _other_flow_recently(db: AsyncSession, flow: AutomationFlow, contact: Contact, within: timedelta = timedelta(hours=24)) -> bool:
    row = (await db.execute(select(AutomationExecution.id).where(
        AutomationExecution.contact_id == contact.id, AutomationExecution.flow_id != flow.id,
        AutomationExecution.created_at > datetime.now(timezone.utc) - within).limit(1))).first()
    return row is not None


async def _recently_broadcast(db: AsyncSession, contact: Contact) -> bool:
    from app.models.broadcast import BroadcastRecipient
    row = (await db.execute(select(BroadcastRecipient.id).where(
        BroadcastRecipient.contact_id == contact.id, BroadcastRecipient.sent_at > datetime.now(timezone.utc) - timedelta(hours=72)).limit(1))).first()
    return row is not None


async def _intent_match(db, tenant, replies: list[CustomReply], text: str) -> CustomReply | None:
    cands = [(r.id, ", ".join(_keywords(r.trigger))) for r in replies if r.match_type != "any"]
    try:
        chosen = await ai_agent.match_intent(db, tenant, text, cands)
    except ai_agent.AIUnavailable as exc:
        log.info("intent matching skipped: %s", exc)
        return None
    return next((r for r in replies if r.id == chosen), None)


async def _apply_reply(db, tenant, account, conv, contact, reply: CustomReply) -> None:
    if reply.reply_text.strip():
        await _bot_text(db, account, conv, contact, reply.reply_text, "custom_reply")
    if reply.attachment:
        try:
            await commerce.send_attachment(db, account, conv, contact, reply.attachment, sender_type="bot", marker="custom_reply", strict=False)
        except (commerce.CommerceError, messaging.SendBlocked) as exc:
            log.info("custom reply catalog not sent: %s", getattr(exc, "message", exc))
    reply.conversations_sent = (reply.conversations_sent or 0) + 1
    if reply.flow_id:
        flow = await db.get(AutomationFlow, reply.flow_id)
        if flow and flow.tenant_id == tenant.id:
            await flow_engine.start_flow(db, flow, contact, conv)
    await db.commit()


async def _show_typing(account, msg: Message | None) -> None:
    """Best effort: a failed typing indicator must never stop the reply."""
    if msg is None or not msg.wamid:
        return
    try:
        await messaging.client_for(account).mark_read(account.phone_number_id, msg.wamid, typing=True)
    except Exception as exc:  # noqa: BLE001
        log.info("typing indicator failed: %s", exc)


async def _guard_send(db, tenant, account, conv, contact, text: str, marker: str, handoff: bool) -> str:
    """A guard answered instead of the AI (Phase 3C). A handoff labels the chat for the team and pauses the AI."""
    await _bot_text(db, account, conv, contact, text, marker)
    if handoff:
        conv.labels = sorted({*(conv.labels or []), "needs-human"})
        ai_pause.pause(conv, tenant)
        await assignment.assign_new(db, tenant, conv)
    await db.commit()
    return marker.replace("guard:", "guard_")


async def _ai_reply(db, tenant, account, conv, contact, text: str, msg: Message | None = None) -> str:
    started = time.monotonic()
    # Phase 3C guards run before any generation. Health first: a health question never gets a generated answer.
    business = (ai_agent.get_config(tenant).get("business_name") or tenant.name or "our business")
    health = await guards.is_health_workspace(db, tenant)
    if health:
        kind = guards.is_health_text_rule(text)
        if kind is not None:
            return await _guard_send(db, tenant, account, conv, contact, guards.health_text(kind, text), f"guard:{kind}", handoff=True)
    button = msg is not None and getattr(msg, "type", None) in ("button", "interactive")  # replies to our own messages
    if await guards.classify_scope(db, tenant, text, button=button) == "out":
        return await _guard_send(db, tenant, account, conv, contact, guards.refusal_text(text, business), "guard:out_of_scope", handoff=False)
    await _show_typing(account, msg)
    try:
        result = await ai_agent.answer(db, tenant, conv, contact, text)
    except ai_agent.AIUnavailable as exc:
        log.info("AI reply skipped for tenant %s: %s", tenant.id, exc)
        return "ai_unavailable"
    # Output check: the model's own reply must not carry dosage advice (health) or code/off-business content.
    blocked = guards.output_block(result.reply, health=health)
    if blocked == "health_dosage":
        return await _guard_send(db, tenant, account, conv, contact, guards.health_text("health_handoff", text), "guard:health_output_blocked", handoff=True)
    if blocked == "off_business":
        return await _guard_send(db, tenant, account, conv, contact, guards.refusal_text(text, business), "guard:output_blocked", handoff=False)
    await db.commit()  # persist usage counter + collected lead fields
    # reply like a person typing: at least `reply_delay_seconds` after the message (the model's time counts toward it)
    await _pause(max(0.0, ai_agent.get_config(tenant)["reply_delay_seconds"] - (time.monotonic() - started)))
    # Phase 3B: the AI coach reads these two fields to find the replies the AI was unsure about
    await _bot_text_ai(db, account, conv, contact, result.reply, result.options, extra={"confidence": result.confidence, "handoff": result.handoff})
    if result.handoff:  # flag it for the team; the AI keeps replying until someone turns the Bot toggle off
        conv.labels = sorted({*(conv.labels or []), "needs-human"})
        await assignment.assign_new(db, tenant, conv)
        await db.commit()
        return "ai_handoff"
    return "ai"


async def _bot_text_ai(db, account, conv, contact, text: str, options: list[str] | None = None, extra: dict | None = None) -> None:
    """Send the AI reply, with its suggested options as tap buttons; if WhatsApp rejects the buttons, send plain text instead."""
    try:
        msg = await messaging.send_message(db, account, conv, contact, sender_type="ai", extra_payload={"auto": "ai", **(extra or {})}, strict=False,
                                           **ai_agent.reply_message(text, options or []))
        if msg.type == "interactive" and msg.status == "failed":
            await messaging.send_message(db, account, conv, contact, kind="text", text=text, sender_type="ai", extra_payload={"auto": "ai", **(extra or {})}, strict=False)
    except messaging.SendBlocked as exc:
        log.info("AI reply blocked: %s", exc.message)
