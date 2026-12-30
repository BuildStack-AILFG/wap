"""Revenue autopilot engine (Phase 3A).

Every customer message an autopilot play sends passes through `run_batch`, which checks, in this order:
opt-in and opt-out (send_eligibility), the 72h gap across all plays, the play's own frequency cap, the 24h window, the
template (approved and of the play's category), the play's daily cap, the monthly budget, and quiet hours. Only then is the
message handed to messaging.send_message, the same path the broadcast and tools code uses.

Standing authorization: a play becomes active when the owner approves it. The first run after approval sends nothing and
creates one pending approval (the first-batch review) that shows the first five messages. Approving that review lets the
play run on its own within the authorization. Any change to the template, the audience rules or the caps makes the
authorization stale, and the play needs approval again.

See docs/PHASE3A_REVENUE_AUTOPILOT.md for the rules and the reasons used in the activity feed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import session as db_session
from app.models.ai_action import AiPendingAction
from app.models.autopilot import AutopilotPlay, AutopilotSend, AutopilotSnapshot
from app.models.billing import PaymentLink
from app.models.commerce import Order
from app.models.contact import Contact
from app.models.conversation import Conversation, Message
from app.models.tenant import Tenant
from app.models.template import WhatsAppTemplate
from app.models.whatsapp_account import WhatsAppAccount
from app.services import broadcasts, entitlements, outbound_webhooks, review_engine, send_eligibility, team_hub
from app.services.ai import agent as ai_agent
from app.services.ai import pause as ai_pause
from app.services.revenue_autopilot import plays as P
from app.services.revenue_autopilot import (
    ATTRIBUTION_WINDOW_OTHER, ATTRIBUTION_WINDOW_PAYMENT, DEFAULT_CONTACT_GAP_HOURS, DEFAULT_DAILY_CAPS, DEFAULT_MONTHLY_BUDGET_PAISE,
    DEFAULT_QUIET_HOURS, FEATURE, MAX_DAILY_CAP, MAX_MONTHLY_BUDGET_PAISE, PLAY_RUN_EVERY, QUALITY_ORDER, SCAN_EVERY, SETTING,
)
from app.services.tools import core as tools
from app.services.whatsapp import messaging
from app.services.whatsapp import templates as wa_templates
from app.services.whatsapp.graph import GraphError

log = logging.getLogger(__name__)

SENT_OUTCOMES = ("queued", "sent", "delivered", "read", "replied", "paid")   # rows that used a cap or budget
CAP_REASONS = {"daily_cap", "monthly_budget"}                                  # counted, never written as a row

PROBLEM_TEXT = {
    "review_link_missing": "Add your Google review link first (Reviews card).",
    "review_template_missing_private_offer": "The review template must offer \"Tell us privately\". Edit the template or choose another.",
    "paused_all": "All autopilot is paused.",
    "not_set_up": "This play is not set up yet.",
    "disabled": "This play is switched off.",
    "revoked": "This play's approval was revoked.",
    "paused": "This play is paused.",
    "not_approved": "This play is not approved yet.",
    "template_missing": "Choose an approved template for this play.",
    "template_not_approved": "The template is not approved by Meta yet.",
    "needs_reapproval": "The template, audience or caps changed. Approve the play again.",
    "first_batch_pending": "Waiting for the first-batch review.",
    "first_batch_rejected": "The first-batch review was rejected.",
}

AI_PROMPT = ("Write one short, friendly follow-up to this customer. The conversation went quiet after a reply from the business. "
             "Ask if they still need help, in one or two lines. Do not invent prices, offers or dates.")


class EngineError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


class _Skip(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---- tenant settings -------------------------------------------------------------------------------------------------------

def settings_of(tenant: Tenant) -> dict:
    return dict((tenant.settings or {}).get(SETTING) or {})


def cfg(tenant: Tenant) -> dict:
    raw = settings_of(tenant)
    caps = dict(DEFAULT_DAILY_CAPS)
    for k, v in (raw.get("daily_caps") or {}).items():
        if k in caps:
            caps[k] = int(v)
    quiet = {**DEFAULT_QUIET_HOURS, **(raw.get("quiet_hours") or {})}
    return {
        "daily_caps": caps,
        "monthly_budget_paise": int(raw.get("monthly_budget_paise", DEFAULT_MONTHLY_BUDGET_PAISE)),
        "quiet_hours": {"start": int(quiet["start"]), "end": int(quiet["end"])},
        "contact_gap_hours": int(raw.get("contact_gap_hours", DEFAULT_CONTACT_GAP_HOURS)),
        "paused_all": bool(raw.get("paused_all")),
        "paused_reason": raw.get("paused_reason"),
        "last_scan_at": raw.get("last_scan_at"),
    }


async def save_cfg(db: AsyncSession, tenant: Tenant, patch: dict) -> dict:
    raw = settings_of(tenant)
    if "daily_caps" in patch:
        caps = {**cfg(tenant)["daily_caps"]}
        for k, v in (patch["daily_caps"] or {}).items():
            if k not in DEFAULT_DAILY_CAPS:
                raise EngineError("invalid_input", f"Unknown play '{k}'.")
            if not isinstance(v, int) or not 0 <= v <= MAX_DAILY_CAP:
                raise EngineError("invalid_input", f"A daily cap must be a whole number from 0 to {MAX_DAILY_CAP}.")
            caps[k] = v
        raw["daily_caps"] = caps
    if "monthly_budget_paise" in patch:
        v = patch["monthly_budget_paise"]
        if not isinstance(v, int) or not 0 <= v <= MAX_MONTHLY_BUDGET_PAISE:
            raise EngineError("invalid_input", "The monthly budget is out of range.")
        raw["monthly_budget_paise"] = v
    if "quiet_hours" in patch:
        q = patch["quiet_hours"] or {}
        start, end = q.get("start"), q.get("end")
        if not (isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= 24):
            raise EngineError("invalid_input", "Quiet hours must be whole hours with start before end, from 0 to 24.")
        raw["quiet_hours"] = {"start": start, "end": end}
    if "contact_gap_hours" in patch:
        v = patch["contact_gap_hours"]
        if not isinstance(v, int) or not 1 <= v <= 720:
            raise EngineError("invalid_input", "The contact gap must be between 1 and 720 hours.")
        raw["contact_gap_hours"] = v
    if "paused_all" in patch:
        paused = bool(patch["paused_all"])
        raw["paused_all"] = paused
        raw["paused_reason"] = (patch.get("paused_reason") or "owner") if paused else None
    tenant.settings = {**(tenant.settings or {}), SETTING: raw}
    await db.commit()
    await db.refresh(tenant)
    return cfg(tenant)


def effective_caps(c: dict, quality: str) -> dict:
    caps = dict(c["daily_caps"])
    if quality == "YELLOW":
        caps = {k: v // 2 for k, v in caps.items()}
    return caps


async def quality(db: AsyncSession, tenant: Tenant) -> str:
    """Worst number-quality rating across the tenant's connected numbers (RED > YELLOW > GREEN), UNKNOWN if none is known."""
    ratings = (await db.execute(select(WhatsAppAccount.quality_rating).where(
        WhatsAppAccount.tenant_id == tenant.id, WhatsAppAccount.status == "connected"))).scalars().all()
    known = [r for r in ratings if r in QUALITY_ORDER]
    if not known:
        return "UNKNOWN"
    return max(known, key=lambda r: QUALITY_ORDER[r])


async def primary_account(db: AsyncSession, tenant: Tenant) -> WhatsAppAccount | None:
    return (await db.execute(select(WhatsAppAccount).where(WhatsAppAccount.tenant_id == tenant.id, WhatsAppAccount.status == "connected")
                             .order_by(WhatsAppAccount.created_at).limit(1))).scalar_one_or_none()


def _day_start(now: datetime, tz) -> datetime:
    local = now.astimezone(tz)
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def _month_start(now: datetime, tz) -> datetime:
    local = now.astimezone(tz)
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


# ---- plays, templates and the rules fingerprint ----------------------------------------------------------------------------

async def play_row(db: AsyncSession, tenant_id: uuid.UUID, key: str) -> AutopilotPlay | None:
    return (await db.execute(select(AutopilotPlay).where(AutopilotPlay.tenant_id == tenant_id, AutopilotPlay.play_key == key))).scalar_one_or_none()


async def ensure_play(db: AsyncSession, tenant: Tenant, key: str) -> AutopilotPlay:
    play = await play_row(db, tenant.id, key)
    if play is None:
        play = AutopilotPlay(tenant_id=tenant.id, play_key=key, enabled=True, settings=dict(P.PLAYS[key].defaults), status="none",
                             first_batch_status="none")
        db.add(play)
        await db.flush()
    return play


async def template_for(db: AsyncSession, play: AutopilotPlay) -> WhatsAppTemplate | None:
    if not play.template_id:
        return None
    tpl = await db.get(WhatsAppTemplate, play.template_id)
    if tpl is None or tpl.is_deleted or tpl.tenant_id != play.tenant_id:
        return None
    return tpl


def _fingerprint(tpl: WhatsAppTemplate | None) -> dict | None:
    if tpl is None:
        return None
    return {"name": tpl.name, "language": tpl.language, "category": tpl.category, "body": tpl.body, "header_type": tpl.header_type,
            "header_text": tpl.header_text, "footer": tpl.footer, "buttons": tpl.buttons or [], "status": tpl.status}


def template_version(tpl: WhatsAppTemplate | None) -> str | None:
    fp = _fingerprint(tpl)
    return hashlib.sha256(json.dumps(fp, sort_keys=True, default=str).encode()).hexdigest()[:16] if fp else None


def rules_hash(c: dict, play: AutopilotPlay, tpl: WhatsAppTemplate | None) -> str:
    """Everything a standing authorization depends on. Changing any of it makes the authorization stale."""
    settings = {k: v for k, v in (play.settings or {}).items() if k not in ("last_run_at",)}
    payload = {"play": play.play_key, "template_id": str(play.template_id) if play.template_id else None, "template": _fingerprint(tpl),
               "settings": settings, "daily_cap": c["daily_caps"].get(play.play_key), "monthly_budget_paise": c["monthly_budget_paise"],
               "quiet_hours": c["quiet_hours"], "contact_gap_hours": c["contact_gap_hours"]}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def rules_snapshot(c: dict, play: AutopilotPlay, tpl: WhatsAppTemplate) -> dict:
    return {"hash": rules_hash(c, play, tpl), "template_id": str(tpl.id), "template_version": template_version(tpl), "category": tpl.category,
            "daily_cap": c["daily_caps"].get(play.play_key), "monthly_budget_paise": c["monthly_budget_paise"], "quiet_hours": c["quiet_hours"],
            "contact_gap_hours": c["contact_gap_hours"], "settings": {k: v for k, v in (play.settings or {}).items() if k != "last_run_at"}}


async def static_problem(db: AsyncSession, tenant: Tenant, play: AutopilotPlay | None) -> str | None:
    """Why this play may not send now, not counting the first-batch review. Read-only."""
    c = cfg(tenant)
    if c["paused_all"]:
        return "paused_all"
    if play is None:
        return "not_set_up"
    if not play.enabled:
        return "disabled"
    if play.status == "revoked":
        return "revoked"
    if play.status == "paused":
        return "paused"
    if play.status == "needs_reapproval":
        return "needs_reapproval"
    if play.status == "none":
        return "not_approved"
    if play.template_id is None:
        return "template_missing"
    tpl = await template_for(db, play)
    if tpl is None:
        return "template_missing"
    if (play.rules_snapshot or {}).get("hash") != rules_hash(c, play, tpl):
        return "needs_reapproval"
    if tpl.status != "approved" or tpl.category != P.PLAYS[play.play_key].category:
        return "template_not_approved"
    if play.play_key == "review_request":  # Phase 3B: the review link must be valid, and every customer must see the private option
        if not review_engine.valid_review_url(review_engine.review_url(tenant)):
            return "review_link_missing"
        if review_engine.PRIVATE_PHRASE not in (tpl.body or "").lower():
            return "review_template_missing_private_offer"
    return None


REVENUE_KEYS = [k for k, s in P.PLAYS.items() if s.feature == FEATURE]  # the revenue page lists these; review_request has its own card


async def revenue_play_keys(db: AsyncSession, tenant: Tenant) -> list[str]:
    return [k for k in REVENUE_KEYS if await entitlements.has_feature(db, tenant, FEATURE)]


async def enabled_play_keys(db: AsyncSession, tenant: Tenant) -> list[str]:
    """The plays this plan includes (revenue_autopilot or review_engine, per play). Each play is gated by its own feature key."""
    return [key for key, spec in P.PLAYS.items() if await entitlements.has_feature(db, tenant, spec.feature)]


async def authorization_problem(db: AsyncSession, tenant: Tenant, play: AutopilotPlay | None) -> str | None:
    """None only when the play may send without a per-send approval: active, approved template, rules unchanged, first batch approved."""
    problem = await static_problem(db, tenant, play)
    if problem:
        return problem
    if play.first_batch_status == "rejected":
        return "first_batch_rejected"
    if play.first_batch_status != "approved":
        return "first_batch_pending"
    return None


def status_label(play: AutopilotPlay | None, problem: str | None) -> str:
    if play is None or play.status == "none":
        return "Not approved"
    if play.status == "revoked":
        return "Revoked"
    if play.status == "needs_reapproval" or problem == "needs_reapproval":
        return "Needs re-approval"
    if play.status == "paused" or problem == "first_batch_rejected":
        return "Paused"
    if not play.enabled:
        return "Off"
    if problem == "first_batch_pending":
        return "Waiting for first-batch review"
    if problem:
        return f"Blocked: {PROBLEM_TEXT.get(problem, problem)}"
    return "Active"


async def mark_stale(db: AsyncSession, tenant: Tenant, play: AutopilotPlay) -> None:
    """After an owner edits a play or the caps: a standing authorization whose rules no longer match needs a new approval."""
    if not play.rules_snapshot or play.status not in ("active", "paused"):
        return
    tpl = await template_for(db, play)
    if (play.rules_snapshot or {}).get("hash") != rules_hash(cfg(tenant), play, tpl):
        play.status = "needs_reapproval"


async def sync_statuses(db: AsyncSession, tenant: Tenant) -> int:
    """Persist 'needs re-approval' for any active play whose rules changed. Never re-activates anything."""
    changed = 0
    for play in (await db.execute(select(AutopilotPlay).where(AutopilotPlay.tenant_id == tenant.id, AutopilotPlay.status == "active"))).scalars().all():
        if await static_problem(db, tenant, play) == "needs_reapproval":
            play.status = "needs_reapproval"
            changed += 1
    if changed:
        await db.flush()
    return changed


# ---- planning: who would get a message, and why not --------------------------------------------------------------------------

@dataclass
class Item:
    cand: P.Candidate
    action: str                 # send | skip
    reason: str | None = None
    mode: str | None = None     # template | ai
    cost: int = 0               # paise, labelled estimate
    record: bool = True         # whether a skip is written as an activity row


async def _history(db: AsyncSession, tenant: Tenant, now: datetime) -> dict:
    # Phase 3B: long enough for the longest frequency window (review_request: 90 days), not just the 31 days the 3A plays needed.
    since = now - timedelta(days=max(31, max(s.freq_window_days for s in P.PLAYS.values())))
    rows = (await db.execute(select(AutopilotSend.contact_id, AutopilotSend.play_key, AutopilotSend.ref_id, AutopilotSend.sent_at,
                                    AutopilotSend.outcome, AutopilotSend.cost_estimate).where(
        AutopilotSend.tenant_id == tenant.id, AutopilotSend.sent_at >= since, AutopilotSend.outcome.in_(SENT_OUTCOMES)))).all()
    skips = (await db.execute(select(AutopilotSend.contact_id, AutopilotSend.play_key, AutopilotSend.skipped_reason).where(
        AutopilotSend.tenant_id == tenant.id, AutopilotSend.sent_at >= now - timedelta(hours=24), AutopilotSend.outcome == "skipped"))).all()
    return {"rows": rows, "recent_skips": {(c, k, r) for c, k, r in skips}}


def _followed_since_inbound(times: list, conv) -> bool:
    """True when an autopilot follow-up already went to this customer after their last message."""
    last_in = conv.last_inbound_at if conv is not None else None
    return last_in is not None and any(t > last_in for t in times)


async def plan(db: AsyncSession, tenant: Tenant, key: str, play: AutopilotPlay | None, now: datetime, *, use_caps: bool) -> dict:
    """Decide for every candidate of one play. Read-only. use_caps=False gives the audience picture (used by the scan and preview)."""
    spec = P.PLAYS[key]
    c = cfg(tenant)
    tz = team_hub.tenant_tz(tenant)
    q = await quality(db, tenant)
    caps = effective_caps(c, q)
    settings = play.settings if play else {}
    cands = await P.audience(db, tenant, key, settings, now)

    hist = await _history(db, tenant, now)
    last_any: dict[uuid.UUID, datetime] = {}
    per_contact_play: dict[tuple, list[datetime]] = defaultdict(list)
    per_ref: dict[tuple, list[datetime]] = defaultdict(list)
    sent_today: Counter = Counter()
    spent_month = 0
    day0, month0 = _day_start(now, tz), _month_start(now, tz)
    for cid, pkey, ref, sent_at, _outcome, cost in hist["rows"]:
        if cid is not None:
            last_any[cid] = max(last_any.get(cid, sent_at), sent_at)
            per_contact_play[(cid, pkey)].append(sent_at)
        per_ref[(pkey, ref)].append(sent_at)
        if sent_at >= day0:
            sent_today[pkey] += 1
        if sent_at >= month0:
            spent_month += cost or 0

    tpl = await template_for(db, play) if play else None
    tpl_reason = None
    if play is None or tpl is None:
        tpl_reason = "no_template"
    elif tpl.status != "approved":
        tpl_reason = "template_not_approved"
    elif tpl.category != spec.category:
        tpl_reason = "template_category"
    account = await primary_account(db, tenant)
    contacts = [cand.contact.id for cand in cands]
    convs: dict[uuid.UUID, Conversation] = {}
    if contacts:
        for conv in (await db.execute(select(Conversation).where(Conversation.tenant_id == tenant.id, Conversation.contact_id.in_(contacts))
                                      .order_by(Conversation.last_message_at.desc().nullslast()))).scalars().all():
            convs.setdefault(conv.contact_id, conv)

    gap = timedelta(hours=c["contact_gap_hours"])
    items: list[Item] = []
    eligible = 0
    for cand in cands:
        cid = cand.contact.id
        reason = send_eligibility.autopilot_block_reason(cand.contact)
        mode = None
        cost = 0
        if reason is None and cid in last_any and now - last_any[cid] < gap:
            reason = "contact_gap"
        if reason is None:
            if spec.freq_kind == "ref":
                times = per_ref.get((key, cand.ref_id), [])
                if key == "renewal_reminder" and times:
                    reason = "cycle_already_sent"
                elif len(times) >= spec.freq_max:
                    reason = "reminder_limit"
                elif times and spec.freq_spacing_hours and now - max(times) < timedelta(hours=spec.freq_spacing_hours):
                    reason = "reminder_spacing"
            else:
                times = [t for t in per_contact_play.get((cid, key), []) if now - t < timedelta(days=spec.freq_window_days)]
                if len(times) >= spec.freq_max:
                    reason = "frequency_cap"
        conv = convs.get(cid)
        if reason is None and key == "lead_followup" and conv is not None and messaging.window_open(conv, now) \
                and _followed_since_inbound(per_contact_play.get((cid, key), []), conv):
            # The AI follow-up already went out after this customer's last message. The next one waits for the window to close.
            reason = "waiting_for_window_close"
        if reason is None:
            in_window = bool(key == "lead_followup" and conv is not None and messaging.window_open(conv, now))
            mode = "ai" if in_window else "template"
            # The template and the number block sending only. The scan and preview still count the audience without them.
            if mode == "template":
                if use_caps and tpl_reason:
                    reason = tpl_reason
                elif use_caps and account is None:
                    reason = "no_connected_number"
                cost = P.COST_PAISE[spec.category]
            else:
                if use_caps and account is None:
                    reason = "no_connected_number"
                cost = P.COST_PAISE["IN_WINDOW"]
        if reason is None and use_caps:
            if sent_today[key] >= caps.get(key, 0):
                reason = "daily_cap"
            elif spent_month + cost > c["monthly_budget_paise"]:
                reason = "monthly_budget"
        if reason is not None:
            known = (cid, key, reason) in hist["recent_skips"]
            items.append(Item(cand, "skip", reason, mode, cost, record=(reason not in CAP_REASONS and not known)))
            continue
        # this one will send: later candidates in the same plan see it as sent (no two sends to one contact in one run)
        eligible += 1
        sent_today[key] += 1
        spent_month += cost
        last_any[cid] = now
        per_contact_play[(cid, key)].append(now)
        per_ref[(key, cand.ref_id)].append(now)
        items.append(Item(cand, "send", None, mode, cost))
    skipped = Counter(i.reason for i in items if i.action == "skip")
    return {"items": items, "eligible": eligible, "skipped": dict(skipped), "candidates": len(cands), "quality": q,
            "caps": caps, "sent_today": dict(sent_today), "spent_month": spent_month, "template_problem": tpl_reason}


# ---- sends --------------------------------------------------------------------------------------------------------------------

def _mapping(spec: P.PlaySpec) -> dict:
    return {"body": {str(i + 1): {"source": f"csv:{f}"} for i, f in enumerate(spec.variables)}, "fallback": "there"}


async def _conv_for(db: AsyncSession, tenant: Tenant, contact_id: uuid.UUID) -> Conversation | None:
    return (await db.execute(select(Conversation).where(Conversation.tenant_id == tenant.id, Conversation.contact_id == contact_id)
                             .order_by(Conversation.last_message_at.desc().nullslast()).limit(1))).scalar_one_or_none()


async def _send_one(db: AsyncSession, tenant: Tenant, play: AutopilotPlay, item: Item, now: datetime) -> Message:
    spec = P.PLAYS[play.play_key]
    cand = item.cand
    conv = await _conv_for(db, tenant, cand.contact.id)
    if conv is not None and ai_pause.is_paused(conv, now):
        raise _Skip("ai_paused")  # Phase 3C: the owner is handling this conversation
    if item.mode == "ai":
        if conv is None or not messaging.window_open(conv, now):
            raise _Skip("window_closed")
        try:
            ai_agent.connection(tenant)
        except ai_agent.AIUnavailable:
            raise _Skip("ai_unavailable")
        account = await db.get(WhatsAppAccount, conv.account_id)
        result = await ai_agent.answer(db, tenant, conv, cand.contact, "Write the follow-up message now.", extra_instructions=AI_PROMPT)
        if result.handoff or not (result.reply or "").strip():
            raise _Skip("ai_handoff")
        return await messaging.send_message(db, account, conv, cand.contact, kind="text", text=result.reply, sender_type="autopilot", strict=True)

    tpl = await template_for(db, play)
    account = (await db.get(WhatsAppAccount, conv.account_id)) if conv else await primary_account(db, tenant)
    if account is None:
        raise _Skip("no_connected_number")
    values = broadcasts.resolve_variables(tpl, _mapping(spec), cand.contact, cand.row)
    comps = wa_templates.build_send_components(tpl, body=values.get("body"), header_text=values.get("header_text"),
                                               header_media=values.get("header_media"), buttons=values.get("buttons"))
    conv, _ = await messaging.get_or_create_conversation(db, account, cand.contact)
    return await messaging.send_message(
        db, account, conv, cand.contact, kind="template", template_name=tpl.name, template_language=tpl.language, template_components=comps,
        template_preview=wa_templates.render_preview(tpl, values.get("body")), marketing=tpl.category == "MARKETING", sender_type="autopilot",
        strict=True,
    )


def _row(tenant: Tenant, play_key: str, cand: P.Candidate, *, outcome: str, now: datetime, authorization_id: uuid.UUID | None,
         reason: str | None = None, in_window: bool = False, cost: int = 0, template_id: uuid.UUID | None = None) -> AutopilotSend:
    return AutopilotSend(tenant_id=tenant.id, play_key=play_key, contact_id=cand.contact.id, ref_type=cand.ref_type, ref_id=cand.ref_id,
                         authorization_id=authorization_id, template_id=template_id, in_window=in_window, cost_estimate=cost, sent_at=now,
                         outcome=outcome, skipped_reason=reason, recovered_amount=0)


async def run_batch(db: AsyncSession, tenant: Tenant, play: AutopilotPlay, now: datetime) -> dict:
    """Send what the rules allow right now. Caller has already checked the authorization."""
    c = cfg(tenant)
    tz = team_hub.tenant_tz(tenant)
    hour = now.astimezone(tz).hour
    play.settings = {**(play.settings or {}), "last_run_at": now.isoformat()}
    if not (c["quiet_hours"]["start"] <= hour < c["quiet_hours"]["end"]):
        return {"sent": 0, "failed": 0, "skipped": {"quiet_hours": 1}, "eligible": 0, "quiet_hours": True}
    p = await plan(db, tenant, play.play_key, play, now, use_caps=True)
    sent = failed = 0
    skipped: Counter = Counter()
    for item in p["items"]:
        cand = item.cand
        if item.action == "skip":
            skipped[item.reason] += 1
            if item.record:
                db.add(_row(tenant, play.play_key, cand, outcome="skipped", reason=item.reason, now=now, authorization_id=play.id, cost=0))
            continue
        row = _row(tenant, play.play_key, cand, outcome="queued", now=now, authorization_id=play.id, in_window=item.mode == "ai",
                   cost=item.cost, template_id=play.template_id if item.mode == "template" else None)
        db.add(row)
        await db.flush()  # queued: decided, not yet handed to Meta. A STOP that arrives now cancels it (cancel_queued_for_contact).
        await db.refresh(cand.contact)
        reason = send_eligibility.autopilot_block_reason(cand.contact)
        if reason:
            row.outcome, row.skipped_reason, row.cost_estimate = "skipped", reason, 0
            skipped[reason] += 1
            continue
        try:
            msg = await _send_one(db, tenant, play, item, now)
        except _Skip as exc:
            row.outcome, row.skipped_reason, row.cost_estimate = "skipped", exc.reason, 0
            skipped[exc.reason] += 1
            continue
        except messaging.SendBlocked as exc:
            row.outcome, row.skipped_reason, row.cost_estimate = "skipped", exc.code, 0
            skipped[exc.code] += 1
            continue
        except GraphError as exc:
            row.outcome, row.skipped_reason, row.detail = "failed", "meta_error", str(exc)[:300]
            row.cost_estimate = 0
            failed += 1
            if exc.is_rate_limited or exc.is_auth_error:
                break
            continue
        row.outcome, row.message_id = "sent", msg.id
        sent += 1
    await db.flush()
    return {"sent": sent, "failed": failed, "skipped": dict(skipped), "eligible": p["eligible"], "quiet_hours": False}


async def cancel_queued_for_contact(db: AsyncSession, contact_id: uuid.UUID) -> int:
    """STOP: any autopilot send to this contact that is still queued is cancelled now."""
    rows = (await db.execute(select(AutopilotSend).where(AutopilotSend.contact_id == contact_id, AutopilotSend.outcome == "queued"))).scalars().all()
    for row in rows:
        row.outcome, row.skipped_reason = "skipped", "stop_received"
    return len(rows)


# ---- standing authorization and the first-batch review ------------------------------------------------------------------------

async def open_review(db: AsyncSession, tenant: Tenant, key: str) -> AiPendingAction | None:
    return (await db.execute(select(AiPendingAction).where(
        AiPendingAction.tenant_id == tenant.id, AiPendingAction.tool == P.PLAYS[key].tool, AiPendingAction.status == "pending",
        AiPendingAction.args["play_key"].as_string() == key, AiPendingAction.args["first_batch"].as_boolean().is_(True),
    ).order_by(AiPendingAction.created_at.desc()).limit(1))).scalar_one_or_none()


async def preview(db: AsyncSession, tenant: Tenant, key: str, play: AutopilotPlay | None, now: datetime, n: int = 5) -> dict:
    """The audience and the first n messages, as the owner would see them. Nothing is sent."""
    spec = P.PLAYS[key]
    p = await plan(db, tenant, key, play, now, use_caps=False)
    tpl = await template_for(db, play) if play else None
    first = []
    for item in [i for i in p["items"] if i.action == "send"][:n]:
        if item.mode == "template" and tpl is not None:
            try:
                values = broadcasts.resolve_variables(tpl, _mapping(spec), item.cand.contact, item.cand.row)
                text = wa_templates.render_preview(tpl, values.get("body"))
            except Exception:  # noqa: BLE001 — a template that needs more details still gets a preview, just without the text
                text = "This template needs details that the play cannot fill. Fix the template before approving."

        elif item.mode == "template":
            text = "Choose an approved template to see the exact message."
        else:
            text = "A short follow-up written by your AI agent from your knowledge base. Generated when it is sent."
        first.append({"first_name": item.cand.row.get("first_name") or "there", "text": text, "mode": item.mode or "template",
                      "ref_type": item.cand.ref_type, "cost_paise": item.cost})
    return {"plan": p, "first": first}


async def approve_play(db: AsyncSession, tenant: Tenant, user_id: uuid.UUID | None, key: str, now: datetime) -> dict:
    spec = P.PLAYS[key]
    play = await ensure_play(db, tenant, key)
    c = cfg(tenant)
    tpl = await template_for(db, play)
    if tpl is None:
        raise EngineError("template_missing", "Choose an approved template for this play first.")
    if tpl.status != "approved":
        raise EngineError("template_not_approved", "This template is not approved by Meta yet.")
    if tpl.category != spec.category:
        raise EngineError("template_category", f"This play needs a {spec.category} template.")
    if play.first_batch_status == "approved" and play.status == "paused" and (play.rules_snapshot or {}).get("hash") == rules_hash(c, play, tpl):
        play.status = "active"  # resume a paused play whose rules did not change: no new review needed
        await db.commit()
        return {"status": "active", "review_approval_id": None}
    play.status = "active"
    play.approved_by, play.approved_at, play.revoked_at = user_id, now, None
    play.rules_snapshot = rules_snapshot(c, play, tpl)
    play.first_batch_status = "pending"
    await db.flush()
    review = await ensure_first_batch_review(db, tenant, play, now)
    await db.commit()
    return {"status": "active", "review_approval_id": str(review.approval_id) if review and review.approval_id else None}


async def ensure_first_batch_review(db: AsyncSession, tenant: Tenant, play: AutopilotPlay, now: datetime):
    """Create the one pending first-batch review for a play waiting on it. Returns None when nothing needs one."""
    if play.first_batch_status != "pending" or play.status != "active":
        return None
    if await open_review(db, tenant, play.play_key) is not None:
        return None
    prev = await preview(db, tenant, play.play_key, play, now)
    if not prev["first"]:
        return None  # nobody eligible yet: the review waits until there is someone to show
    args = {"play_key": play.play_key, "first_batch": True, "eligible": prev["plan"]["eligible"], "preview": prev["first"]}
    return await tools.execute(db, tenant, tools.Actor("system"), P.PLAYS[play.play_key].tool, args, force_approval=True)


async def pause_play(db: AsyncSession, tenant: Tenant, key: str) -> None:
    play = await play_row(db, tenant.id, key)
    if play is not None and play.status in ("active", "needs_reapproval"):
        play.status = "paused"
    await db.commit()


async def revoke_play(db: AsyncSession, tenant: Tenant, key: str, now: datetime) -> None:
    play = await play_row(db, tenant.id, key)
    if play is not None:
        play.status, play.revoked_at, play.first_batch_status = "revoked", now, "none"
    await db.commit()


async def on_review_rejected(db: AsyncSession, tenant: Tenant, key: str) -> None:
    play = await play_row(db, tenant.id, key)
    if play is not None:
        play.first_batch_status, play.status = "rejected", "paused"
    await db.commit()


# ---- the money-on-the-table scan -----------------------------------------------------------------------------------------------

async def scan(db: AsyncSession, tenant: Tenant, now: datetime) -> dict:
    out: dict[str, Any] = {}
    total = 0
    for key in await revenue_play_keys(db, tenant):
        spec = P.PLAYS[key]
        play = await play_row(db, tenant.id, key)
        p = await plan(db, tenant, key, play, now, use_caps=False)
        sends = [i for i in p["items"] if i.action == "send"]
        est, kind, label = None, "count", "Counts only"
        if key == "payment_recovery":
            vals = [i.cand.amount for i in sends if i.cand.amount]
            if vals:
                est, kind, label = sum(vals), "exact", "Unpaid payment links"
        elif key == "win_back":
            med = await P.median_paid_paise(db, tenant, now)
            if med is not None and sends:
                est, kind, label = len(sends) * med, "estimate", f"{len(sends)} customers x median paid link ({P.rupees(med)}, last 180 days)"
        elif key == "lead_followup":
            vals = [i.cand.amount for i in sends if i.cand.amount]
            if vals:
                est, kind, label = sum(vals), "deal_value", "Open deal values"
        elif key == "renewal_reminder":
            vals = [i.cand.amount for i in sends if i.cand.amount]
            if vals:
                est, kind, label = sum(vals), "last_paid", "Last paid amounts"
        out[key] = {"title": spec.title, "category": spec.category, "eligible": len(sends), "skipped": p["skipped"],
                    "estimate_paise": est, "estimate_kind": kind, "label": label}
        total += est or 0
    data = {"computed_at": now.isoformat(), "total_paise": total, "plays": out}
    db.add(AutopilotSnapshot(tenant_id=tenant.id, computed_at=now, data=data))
    tenant.settings = {**(tenant.settings or {}), SETTING: {**settings_of(tenant), "last_scan_at": now.isoformat()}}
    await db.flush()
    return data


async def latest_snapshot(db: AsyncSession, tenant: Tenant) -> AutopilotSnapshot | None:
    return (await db.execute(select(AutopilotSnapshot).where(AutopilotSnapshot.tenant_id == tenant.id)
                             .order_by(AutopilotSnapshot.computed_at.desc()).limit(1))).scalar_one_or_none()


# ---- attribution: what the sends recovered ------------------------------------------------------------------------------------

async def attribute(db: AsyncSession, tenant: Tenant, now: datetime) -> int:
    """Recompute recovered amounts and outcomes for the last 31 days. Idempotent: running it twice gives the same numbers."""
    since = now - timedelta(days=31)
    sends = (await db.execute(select(AutopilotSend).where(AutopilotSend.tenant_id == tenant.id, AutopilotSend.sent_at >= since,
                                                          AutopilotSend.outcome.in_(("sent", "delivered", "read", "replied", "paid"))))).scalars().all()
    if not sends:
        return 0
    for s in sends:
        s.recovered_amount = 0
    claimed: set[uuid.UUID] = set()
    reminders = [s for s in sends if s.play_key == "payment_recovery" and s.ref_type == "payment_link" and s.ref_id]
    link_ids = [uuid.UUID(s.ref_id) for s in reminders]
    links = {}
    if link_ids:
        links = {l.id: l for l in (await db.execute(select(PaymentLink).where(PaymentLink.tenant_id == tenant.id, PaymentLink.id.in_(link_ids)))).scalars().all()}
    for s in reminders:
        link = links.get(uuid.UUID(s.ref_id))
        if link and link.status == "paid" and link.paid_at and s.sent_at <= link.paid_at <= s.sent_at + ATTRIBUTION_WINDOW_PAYMENT:
            s.recovered_amount = link.amount
            claimed.add(link.id)
    others = [s for s in sends if s.play_key != "payment_recovery" and s.contact_id]
    by_contact: dict[uuid.UUID, list[AutopilotSend]] = defaultdict(list)
    for s in others:
        by_contact[s.contact_id].append(s)
    if by_contact:
        ids = list(by_contact)
        items = []
        for l in (await db.execute(select(PaymentLink).where(PaymentLink.tenant_id == tenant.id, PaymentLink.status == "paid",
                                                             PaymentLink.paid_at >= since, PaymentLink.contact_id.in_(ids)))).scalars().all():
            if l.id not in claimed:
                items.append((l.contact_id, l.paid_at, l.amount))
        for o in (await db.execute(select(Order).where(Order.tenant_id == tenant.id, Order.payment_status == "paid",
                                                       Order.created_at >= since, Order.contact_id.in_(ids)))).scalars().all():
            items.append((o.contact_id, o.created_at, o.total))
        for cid, when, amount in items:
            if when is None:
                continue
            candidates = [s for s in by_contact[cid] if s.sent_at <= when and when - s.sent_at <= ATTRIBUTION_WINDOW_OTHER]
            if candidates:
                max(candidates, key=lambda s: s.sent_at).recovered_amount += amount
    replied_contacts = {}
    ids = list({s.contact_id for s in others})
    if ids:
        for cid, last_in in (await db.execute(select(Conversation.contact_id, func.max(Conversation.last_inbound_at)).where(
                Conversation.tenant_id == tenant.id, Conversation.contact_id.in_(ids)).group_by(Conversation.contact_id))).all():
            replied_contacts[cid] = last_in
    msg_ids = [s.message_id for s in sends if s.message_id]
    statuses = {}
    if msg_ids:
        statuses = dict((await db.execute(select(Message.id, Message.status).where(Message.id.in_(msg_ids)))).all())
    for s in sends:
        if s.recovered_amount > 0:
            s.outcome = "paid"
            continue
        last_in = replied_contacts.get(s.contact_id) if s.contact_id else None
        if last_in and s.sent_at <= last_in <= s.sent_at + ATTRIBUTION_WINDOW_OTHER:
            s.outcome = "replied"
            continue
        s.outcome = {"read": "read", "delivered": "delivered", "failed": "failed"}.get(statuses.get(s.message_id), "sent")
    await db.flush()
    return len(sends)


# ---- overview -----------------------------------------------------------------------------------------------------------------

async def overview(db: AsyncSession, tenant: Tenant, now: datetime) -> dict:
    c = cfg(tenant)
    tz = team_hub.tenant_tz(tenant)
    snap = await latest_snapshot(db, tenant)
    if snap is None or now - snap.computed_at >= SCAN_EVERY:
        data = await scan(db, tenant, now)
        await db.commit()
    else:
        data = snap.data
    q = await quality(db, tenant)
    plays_rows = {p.play_key: p for p in (await db.execute(select(AutopilotPlay).where(AutopilotPlay.tenant_id == tenant.id))).scalars().all()}
    month0 = _month_start(now, tz)
    views = []
    for key in REVENUE_KEYS:
        spec = P.PLAYS[key]
        play = plays_rows.get(key)
        problem = await static_problem(db, tenant, play) if play else "not_set_up"
        if play and play.status == "active" and problem is None:
            problem = await authorization_problem(db, tenant, play)
        review = await open_review(db, tenant, key) if play else None
        tpl = await template_for(db, play) if play else None
        results = (await db.execute(select(AutopilotSend.outcome, func.count(), func.coalesce(func.sum(AutopilotSend.recovered_amount), 0)).where(
            AutopilotSend.tenant_id == tenant.id, AutopilotSend.play_key == key, AutopilotSend.sent_at >= month0,
            AutopilotSend.outcome.in_(("sent", "delivered", "read", "replied", "paid", "failed"))).group_by(AutopilotSend.outcome))).all()
        sends = sum(n for o, n, _ in results if o != "failed")
        paid = sum(n for o, n, _ in results if o == "paid")
        replies = sum(n for o, n, _ in results if o in ("replied", "paid"))
        recovered = sum(int(r) for _, _, r in results)
        views.append({
            "key": key, "title": spec.title, "category": spec.category, "description": spec.description, "frequency": _freq_text(key),
            "enabled": play.enabled if play else True, "status": play.status if play else "none",
            "status_label": status_label(play, problem), "blocked_reason": PROBLEM_TEXT.get(problem) if problem else None,
            "template": None if tpl is None else {"id": str(tpl.id), "name": tpl.name, "category": tpl.category, "status": tpl.status, "body": tpl.body},
            "settings": {**spec.defaults, **(play.settings if play else {})},
            "daily_cap": c["daily_caps"][key], "effective_daily_cap": effective_caps(c, q)[key],
            "audience": data["plays"].get(key), "review_approval_id": str(review.id) if review else None,
            "review": (review.args or {}).get("preview") if review else None,
            "results": {"sends": sends, "replies": replies, "paid": paid, "recovered_paise": recovered, "failed": sum(n for o, n, _ in results if o == "failed")},
        })
    month_recovered = (await db.execute(select(func.coalesce(func.sum(AutopilotSend.recovered_amount), 0)).where(
        AutopilotSend.tenant_id == tenant.id, AutopilotSend.sent_at >= month0))).scalar_one()
    spent = (await db.execute(select(func.coalesce(func.sum(AutopilotSend.cost_estimate), 0)).where(
        AutopilotSend.tenant_id == tenant.id, AutopilotSend.sent_at >= month0, AutopilotSend.outcome.in_(SENT_OUTCOMES)))).scalar_one()
    rows = (await db.execute(select(AutopilotSend, Contact.name).outerjoin(Contact, Contact.id == AutopilotSend.contact_id).where(
        AutopilotSend.tenant_id == tenant.id).order_by(AutopilotSend.sent_at.desc()).limit(40))).all()
    activity = [{"at": s.sent_at.isoformat(), "play": s.play_key, "contact": P.first_name(name) or "customer", "outcome": s.outcome,
                 "reason": s.skipped_reason, "amount_paise": (s.recovered_amount or 0), "in_window": s.in_window,
                 "cost_paise": s.cost_estimate or 0} for s, name in rows]
    templates = [{"id": str(t.id), "name": t.name, "category": t.category, "body": t.body} for t in (await db.execute(select(WhatsAppTemplate).where(
        WhatsAppTemplate.tenant_id == tenant.id, WhatsAppTemplate.status == "approved", WhatsAppTemplate.is_deleted.is_(False),
        WhatsAppTemplate.category.in_(("UTILITY", "MARKETING"))).order_by(WhatsAppTemplate.name))).scalars().all()]
    return {"paused_all": c["paused_all"], "paused_reason": c["paused_reason"], "quality": q,
            "on_the_table": {"total_paise": data["total_paise"], "computed_at": data["computed_at"]},
            "recovered_month_paise": int(month_recovered), "budget": {"monthly_paise": c["monthly_budget_paise"], "spent_paise": int(spent)},
            "settings": {"daily_caps": c["daily_caps"], "quiet_hours": c["quiet_hours"], "contact_gap_hours": c["contact_gap_hours"],
                         "monthly_budget_paise": c["monthly_budget_paise"]},
            "plays": views, "activity": activity, "templates": templates}


def _freq_text(key: str) -> str:
    spec = P.PLAYS[key]
    if spec.freq_kind == "contact":
        return f"At most {spec.freq_max} per contact every {spec.freq_window_days} days"
    if spec.freq_spacing_hours:
        return f"At most {spec.freq_max} per link, {spec.freq_spacing_hours} hours apart"
    return "Once per renewal cycle"


# ---- the scheduler job --------------------------------------------------------------------------------------------------------

def _due(last: str | None, every: timedelta, now: datetime) -> bool:
    if not last:
        return True
    try:
        return now - datetime.fromisoformat(last) >= every
    except ValueError:
        return True


async def run_tenant(tenant_id: uuid.UUID, now: datetime | None = None) -> dict:
    """One tenant's pass: scan (every 6h), status sync, attribution, quality guard, first-batch reviews, authorized runs."""
    now = now or utcnow()
    out: dict[str, Any] = {"runs": 0, "scanned": False}
    async with db_session.async_session_factory() as db:
        tenant = await db.get(Tenant, tenant_id)
        if tenant is None or not await enabled_play_keys(db, tenant):
            return out
        c = cfg(tenant)
        if _due(c["last_scan_at"], SCAN_EVERY, now):
            await scan(db, tenant, now)
            out["scanned"] = True
        await sync_statuses(db, tenant)
        await attribute(db, tenant, now)
        q = await quality(db, tenant)
        if q == "RED" and not c["paused_all"]:
            await save_cfg(db, tenant, {"paused_all": True, "paused_reason": "quality_red"})
            await outbound_webhooks.emit(tenant.id, "autopilot_paused", {"reason": "quality_red"})
            log.warning("revenue autopilot paused for tenant %s: number quality RED", tenant.id)
        await db.commit()
        for key in await enabled_play_keys(db, tenant):
            play = await play_row(db, tenant.id, key)
            if play is None or not play.enabled:
                continue
            if play.status == "active" and play.first_batch_status == "pending" and not cfg(tenant)["paused_all"]:
                await ensure_first_batch_review(db, tenant, play, now)
                await db.commit()
            if await authorization_problem(db, tenant, play) is not None:
                continue
            if not _due((play.settings or {}).get("last_run_at"), PLAY_RUN_EVERY, now):
                continue
            await tools.execute(db, tenant, tools.Actor("system"), P.PLAYS[key].tool, {"play_key": key})
            out["runs"] += 1
    return out


async def run_due(session_factory=None) -> int:
    """Scheduler job: every tenant that has the feature. A failure in one tenant never stops the others."""
    async with db_session.async_session_factory() as db:
        ids = (await db.execute(select(Tenant.id).where(or_(
            Tenant.id.in_(select(AutopilotPlay.tenant_id).distinct()), Tenant.id.in_(select(AutopilotSnapshot.tenant_id).distinct()))))).scalars().all()
    done = 0
    for tid in ids:
        try:
            result = await run_tenant(tid)
            done += result["runs"] + (1 if result["scanned"] else 0)
        except Exception:  # noqa: BLE001
            log.exception("revenue autopilot failed for tenant %s", tid)
    return done
