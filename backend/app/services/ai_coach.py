"""AI coach (Phase 3B Part 3): a weekly report of what customers asked that the AI could not answer.

- Runs once per calendar week (Monday, from 09:00 in the workspace's time zone), or on demand from the owner's page.
  Only one report per workspace and week: that is also the cap of two AI calls per workspace per week.
- Source: AI replies that were a handoff, had a confidence below the workspace's threshold, or said "I don't know".
  The customer question that came before each one is the unit of analysis.
- Before any model call: phone numbers, emails and customer names are masked (onboarding.inputs.mask_text).
- Output: themes with counts, slow-reply statistics, AI vs human share, and DRAFT FAQ suggestions.
  Nothing reaches the knowledge base here. An owner accepts a suggestion on the AI coach page, and only then does
  the add_knowledge_text tool run (through the tools executor, so the source limit still applies).
"""

from __future__ import annotations

import json
import logging
import re
import statistics
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import session as db_session
from app.models.coach import CoachReport, CoachSuggestion
from app.models.contact import Contact
from app.models.conversation import Conversation, Message
from app.models.tenant import Tenant
from app.services import entitlements, team_hub
from app.services.ai import agent as ai_agent
from app.services.onboarding.inputs import mask_text

log = logging.getLogger(__name__)

FEATURE = "ai_coach"
WINDOW_DAYS = 7
REPORT_HOUR = 9             # local time, Monday
UNANSWERED_HOURS = 2
MAX_AI_CALLS_PER_WEEK = 2   # the theme call and the FAQ draft call; never more in one report
MAX_QUESTIONS = 60          # the most recent flagged questions the model sees
MAX_THEMES = 10
DRAFT_THEMES = 5
REPLY_SENDERS = ("agent", "business_app", "ai", "bot", "flow", "api")
HUMAN_SENDERS = ("agent", "business_app")
DONT_KNOW = re.compile(r"\b(i don'?t know|i do not know|not sure|no information|i'?m unable to|i am unable to|"
                       r"couldn'?t find|could not find|don'?t have (?:that|this|the) (?:information|details))\b", re.I)
PLACEHOLDER_ANSWER = "[write your answer here]"


# Phase 3C: guard replies (app/services/ai/guards.py) by the marker stored in the message payload.
GUARD_MARKERS = {
    "guard:out_of_scope": "out_of_scope", "guard:output_blocked": "output_blocked", "guard:health_handoff": "health_handoff",
    "guard:health_emergency": "health_emergency", "guard:health_output_blocked": "health_handoff", "guard:commerce_blocked": "blocked_commerce",
}
# The guard card (last 7 days) groups the same markers for the owner.
GUARD_CARD = {"out_of_scope": "out_of_scope", "health_handoff": "health_handoffs", "health_emergency": "health_emergencies",
              "output_blocked": "blocked_output", "blocked_commerce": "blocked_commerce"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def week_start(local: datetime) -> date:
    """The Monday of the calendar week that `local` falls in (the report's key)."""
    return (local.date() - timedelta(days=local.weekday()))


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _normal(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", text.lower()).strip()


def _json_object(raw: str | None) -> dict | None:
    if not raw:
        return None
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return None
    try:
        value = json.loads(match.group(0))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


async def _model(db: AsyncSession, tenant: Tenant, system: str, prompt: str, max_tokens: int) -> tuple[str | None, bool]:
    """One model call for the coach. Returns (text or None, whether a call was actually made). No key, no quota or a provider
    failure gives (None, False) and the report still builds from the fallback."""
    try:
        conn = ai_agent.connection(tenant)
        await ai_agent.meter_call(db, tenant, conn.own)
    except ai_agent.AIUnavailable as exc:
        log.info("AI coach model call skipped for tenant %s: %s", tenant.id, exc)
        return None, False
    try:
        text = await ai_agent.complete(conn.key, system=system, messages=[{"role": "user", "content": prompt}],
                                       model=conn.model, max_tokens=max_tokens, provider=conn.provider)
    except ai_agent.AIUnavailable as exc:
        log.info("AI coach model provider failed for tenant %s: %s", tenant.id, exc)
        return None, True
    return text, True


def _themes_without_ai(questions: list[str]) -> list[dict]:
    """Fallback when no model call succeeds: group identical questions after normalising them."""
    groups: dict[str, list[str]] = {}
    for q in questions:
        groups.setdefault(_normal(q), []).append(q)
    ranked = sorted(groups.values(), key=len, reverse=True)[:MAX_THEMES]
    return [{"label": g[0][:80], "count": len(g), "examples": g[:2]} for g in ranked]


async def _themes_with_ai(db: AsyncSession, tenant: Tenant, questions: list[str]) -> tuple[list[dict] | None, int]:
    """Call 1 of at most two: group the masked questions into themes. Returns (themes or None, calls made)."""
    numbered = "\n".join(f"{i + 1}. {q[:300]}" for i, q in enumerate(questions))
    raw, made = await _model(db, tenant, (
        "You group customer questions by theme. Reply with JSON only: {\"themes\": [{\"label\": \"short theme\", \"questions\": [numbers]}]}. "
        "Use only the question numbers you are given. Keep at most 10 themes."), numbered, 700)
    data = _json_object(raw)
    if not data or not isinstance(data.get("themes"), list):
        return None, int(made)
    themes = []
    for t in data["themes"][:MAX_THEMES]:
        idx = [i for i in (t.get("questions") or []) if isinstance(i, int) and 1 <= i <= len(questions)]
        if not idx or not isinstance(t.get("label"), str):
            continue
        themes.append({"label": t["label"].strip()[:80], "count": len(idx), "examples": [questions[i - 1] for i in idx[:2]]})
    themes.sort(key=lambda t: t["count"], reverse=True)
    return (themes or None), int(made)


async def _drafts_with_ai(db: AsyncSession, tenant: Tenant, themes: list[dict]) -> tuple[dict[int, str] | None, int]:
    """Call 2 of at most two: a draft answer per top theme. The owner reviews every draft before it is used."""
    listing = "\n".join(f"{i + 1}. {t['label']} (e.g. {' | '.join(t['examples'])})" for i, t in enumerate(themes))
    raw, made = await _model(db, tenant, (
        "You draft FAQ answers for a business owner to review. Use only facts that appear in the questions. "
        "Where a fact is unknown, write a placeholder in square brackets, for example [add delivery time]. "
        "Reply with JSON only: {\"faqs\": [{\"theme\": number, \"answer\": \"text\"}]}."), listing, 900)
    data = _json_object(raw)
    if not data or not isinstance(data.get("faqs"), list):
        return None, int(made)
    out: dict[int, str] = {}
    for f in data["faqs"]:
        if isinstance(f, dict) and isinstance(f.get("theme"), int) and isinstance(f.get("answer"), str) and f["answer"].strip():
            out[f["theme"]] = f["answer"].strip()[:2000]
    return out, int(made)


async def analyze(db: AsyncSession, tenant: Tenant, now: datetime) -> tuple[dict, list[dict]]:
    """Build the report data and the draft suggestions for the last 7 days. Reads and calls the model; writes nothing."""
    start = now - timedelta(days=WINDOW_DAYS)
    rows = (await db.execute(select(Message.conversation_id, Message.id, Message.direction, Message.sender_type, Message.body,
                                    Message.payload, Message.created_at).where(
        Message.tenant_id == tenant.id, Message.created_at >= start, Message.created_at <= now, Message.type != "reaction",
    ).order_by(Message.conversation_id, Message.created_at))).all()
    by_conv: dict = {}
    for r in rows:
        by_conv.setdefault(r.conversation_id, []).append(r)

    # Slow replies: minutes from a customer's first message in the window to the first business reply.
    waits: list[float] = []
    unanswered = 0
    for msgs in by_conv.values():
        first_in = None
        for m in msgs:
            if m.direction == "in" and first_in is None:
                first_in = m.created_at
            elif m.direction == "out" and first_in is not None and m.sender_type in REPLY_SENDERS:
                waits.append((m.created_at - first_in).total_seconds() / 60)
                break
        last = msgs[-1]
        if last.direction == "in" and last.created_at <= now - timedelta(hours=UNANSWERED_HOURS):
            unanswered += 1

    # Handling share: how many business messages the AI wrote compared with the team.
    outs = [r for r in rows if r.direction == "out"]
    ai_count = sum(1 for r in outs if r.sender_type == "ai")
    human_count = sum(1 for r in outs if r.sender_type in HUMAN_SENDERS)

    # Phase 3C guards: how often the guards answered instead of the AI (refusals, health handoffs, blocked output).
    guard_refusals = {"out_of_scope": 0, "health_handoff": 0, "health_emergency": 0, "output_blocked": 0, "blocked_commerce": 0}
    for r in outs:
        marker = (r.payload or {}).get("auto") if isinstance(r.payload, dict) else None
        if marker in GUARD_MARKERS:
            guard_refusals[GUARD_MARKERS[marker]] += 1

    # Flagged AI replies and the customer question that came just before each one.
    min_conf = ai_agent.get_config(tenant)["min_confidence"]
    questions: list[tuple[str, object]] = []  # (question text, conversation id)
    for msgs in by_conv.values():
        last_question = None
        for m in msgs:
            if m.direction == "in" and (m.body or "").strip():
                last_question = m.body.strip()
            elif m.direction == "out" and m.sender_type == "ai" and last_question:
                payload = m.payload or {}
                conf = payload.get("confidence")
                flagged = payload.get("handoff") is True or (isinstance(conf, (int, float)) and conf < min_conf) or bool(DONT_KNOW.search(m.body or ""))
                if flagged:
                    questions.append((last_question, m.conversation_id))
                last_question = None

    recent = questions[-MAX_QUESTIONS:]
    names = {}
    if recent:
        conv_ids = list({c for _, c in recent})
        for cid, name in (await db.execute(select(Conversation.id, Contact.name).join(Contact, Contact.id == Conversation.contact_id)
                                           .where(Conversation.id.in_(conv_ids)))).all():
            if name:
                names[cid] = name
    masked = [mask_text(q, [names[c]] if c in names else []) for q, c in recent]

    ai_calls = 0
    themes: list[dict] = []
    drafts: dict[int, str] | None = None
    if masked:
        ai_themes, used = await _themes_with_ai(db, tenant, masked)
        ai_calls += used
        themes = ai_themes or _themes_without_ai(masked)
        if ai_themes and ai_calls < MAX_AI_CALLS_PER_WEEK:
            drafts, used = await _drafts_with_ai(db, tenant, themes[:DRAFT_THEMES])
            ai_calls += used

    suggestions = []
    for i, t in enumerate(themes[:DRAFT_THEMES], start=1):
        answer = (drafts or {}).get(i) or PLACEHOLDER_ANSWER
        suggestions.append({"question": t["label"], "count": t["count"], "title": f"FAQ: {t['label']}"[:120],
                            "content": f"Q: {t['label']}\nA: {answer}"})

    data = {
        "window": {"from": _iso(start), "to": _iso(now), "days": WINDOW_DAYS},
        "conversations": len(by_conv),
        "flagged_replies": len(questions),
        "themes": themes,
        "slow_replies": {
            "median_first_reply_minutes": round(statistics.median(waits), 1) if waits else None,
            "replies_measured": len(waits),
            "unanswered_over_2h": unanswered,
        },
        "handling": {
            "ai_messages": ai_count,
            "team_messages": human_count,
            "ai_share": round(ai_count / (ai_count + human_count), 2) if (ai_count + human_count) else None,
        },
        "guard_refusals": guard_refusals,
        "ai_calls": ai_calls,
        "ai_call_cap": MAX_AI_CALLS_PER_WEEK,
    }
    return data, suggestions


async def guard_counts(db: AsyncSession, tenant: Tenant, now: datetime) -> dict:
    """Live counts of the guard replies in the last WINDOW_DAYS days (the guard card on the AI coach page)."""
    start = now - timedelta(days=WINDOW_DAYS)
    rows = (await db.execute(select(Message.payload).where(
        Message.tenant_id == tenant.id, Message.direction == "out", Message.created_at >= start, Message.created_at <= now,
        Message.payload.is_not(None),
    ))).scalars().all()
    counts = {v: 0 for v in GUARD_CARD.values()}
    for payload in rows:
        marker = (payload or {}).get("auto") if isinstance(payload, dict) else None
        category = GUARD_MARKERS.get(marker)
        if category in GUARD_CARD:
            counts[GUARD_CARD[category]] += 1
    return {"window_days": WINDOW_DAYS, "since": _iso(start), **counts}


async def report_for_week(db: AsyncSession, tenant: Tenant, monday: date) -> CoachReport | None:
    return (await db.execute(select(CoachReport).where(CoachReport.tenant_id == tenant.id, CoachReport.week_start == monday))).scalar_one_or_none()


async def generate(db: AsyncSession, tenant: Tenant, now: datetime) -> CoachReport:
    """Build and store this week's report and its draft suggestions. Caller checks there is no report for the week yet."""
    local = now.astimezone(team_hub.tenant_tz(tenant))
    data, suggestions = await analyze(db, tenant, now)
    report = CoachReport(tenant_id=tenant.id, week_start=week_start(local), data=data)
    db.add(report)
    await db.flush()
    for s in suggestions:
        db.add(CoachSuggestion(tenant_id=tenant.id, report_id=report.id, payload=s, status="draft"))
    await db.commit()
    return report


async def run_due(session_factory=None, now: datetime | None = None) -> int:
    """Scheduler job: on Monday from 09:00 local time, one report per tenant per week, for plans with the AI coach."""
    now = now or utcnow()
    made = 0
    factory = session_factory or db_session.async_session_factory
    async with factory() as db:
        for tenant in (await db.execute(select(Tenant))).scalars().all():
            local = now.astimezone(team_hub.tenant_tz(tenant))
            if local.weekday() != 0 or local.hour < REPORT_HOUR:
                continue
            if not await entitlements.has_feature(db, tenant, FEATURE):
                continue
            if await report_for_week(db, tenant, week_start(local)) is not None:
                continue
            try:
                await generate(db, tenant, now)
                made += 1
            except Exception:  # noqa: BLE001 - one workspace must not stop the others
                log.exception("AI coach report failed for tenant %s", tenant.id)
                await db.rollback()
    return made
