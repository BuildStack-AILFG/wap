"""Smart onboarding generation: a resumable, capped job that drafts items from the owner's inputs and the industry playbook.

A run moves through STAGES one step per scheduler tick. Each finished stage is recorded in inputs["stages_done"], so a restart
continues where it stopped. AI calls are capped per run (platform setting, default MAX_AI_CALLS_PER_RUN). Price and policy items always start as
needs_review. Website text and drafts are kept only while the run is generating, then cleared.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.models.knowledge import KnowledgeSource
from app.models.automation_flow import AutomationFlow
from app.models.onboarding import OnboardingItem, OnboardingRun
from app.models.tenant import Tenant
from app.services import entitlements, quotas
from app.services.ai import agent as ai_agent
from app.services.onboarding import (AI_CALLS_SETTING, FEATURE, MAX_AI_CALLS_PER_RUN, REVIEW_ALWAYS, STAGES, OnboardingError)
from app.services.onboarding import inputs as inp
from app.services.playbooks import PLAYBOOKS, get as get_playbook

log = logging.getLogger(__name__)
ANSWER_MAX = 600
ANSWER_KEYS = ("services", "hours", "policy", "offers", "prices")  # owner answers, mapped to the playbook questions by position

KEYWORDS = {
    "salon_spa": ("salon", "spa", "haircut", "facial", "wax", "beauty", "hair"),
    "gym_fitness": ("gym", "fitness", "membership", "trainer", "workout", "yoga"),
    "clinic": ("clinic", "doctor", "patient", "dental", "hospital", "treatment"),
    "real_estate": ("property", "flat", "plot", "rent", "site visit", "builder", "apartment", "broker"),
    "coaching_education": ("course", "coaching", "batch", "admission", "exam", "tuition", "class"),
    "restaurant_cloud_kitchen": ("restaurant", "menu", "delivery", "kitchen", "food", "cafe", "dish"),
    "d2c_retail": ("shop", "product", "store", "brand", "size", "order", "retail"),
}


def _clean_answers(raw: dict | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for key in ANSWER_KEYS:
        value = str((raw or {}).get(key) or "").strip()
        if value:
            out[key] = value[:ANSWER_MAX]
    return out


async def create_run(db: AsyncSession, tenant: Tenant, user_id: uuid.UUID | None, *, consent: bool, website_url: str | None,
                     answers: dict | None, upload: tuple[str, bytes] | None, industry: str | None,
                     now: datetime | None = None) -> OnboardingRun:
    url = inp.validate_url(website_url)
    rows: list[str] = []
    if upload is not None:
        rows = inp.parse_price_upload(upload[0], upload[1])[:500]
    if industry is not None and industry not in PLAYBOOKS:
        raise OnboardingError("Choose one of the listed industries.")
    now = now or datetime.now(timezone.utc)
    run = OnboardingRun(tenant_id=tenant.id, status="queued", industry=industry, consent_chat_history=bool(consent),
                        consent_by=user_id if consent else None, consent_at=now if consent else None,
                        inputs={"website_url": url, "answers": _clean_answers(answers), "upload_rows": rows,
                                "stages_done": [], "industry_confirmed": industry is not None, "warnings": []},
                        created_at=now, updated_at=now)
    db.add(run)
    await db.flush()
    return run


def _done(run: OnboardingRun, stage: str) -> None:
    inputs = dict(run.inputs or {})
    inputs["stages_done"] = [*inputs.get("stages_done", []), stage]
    run.inputs = inputs
    flag_modified(run, "inputs")


def _pending_stage(run: OnboardingRun) -> str | None:
    done = set((run.inputs or {}).get("stages_done", []))
    return next((s for s in STAGES if s not in done), None)


async def ai_call_cap(db: AsyncSession) -> int:
    """AI calls allowed per setup run: the platform setting, clamped to 0..50."""
    value = await entitlements.get_setting(db, AI_CALLS_SETTING, MAX_AI_CALLS_PER_RUN)
    try:
        return max(0, min(50, int(value)))
    except (TypeError, ValueError):
        return MAX_AI_CALLS_PER_RUN


async def _ai_json(db: AsyncSession, tenant: Tenant, run: OnboardingRun, system: str, user: str) -> dict | None:
    """One capped model call. Returns parsed JSON, or None when the cap is reached or no AI is available."""
    if run.ai_calls_used >= await ai_call_cap(db):
        return None
    try:
        conn = ai_agent.connection(tenant)
        await ai_agent._meter(db, tenant, conn.own)  # noqa: SLF001 — same metering as the agent's replies
    except Exception:  # AIUnavailable or the plan's AI quota: fall back to owner answers and playbook text
        return None
    run.ai_calls_used += 1
    try:
        raw = await ai_agent.complete(conn.key, system=system, messages=[{"role": "user", "content": user}], model=conn.model,
                                      max_tokens=900, provider=conn.provider)
        return ai_agent._parse_json(raw)  # noqa: SLF001
    except Exception:  # noqa: BLE001 — a bad or failed model answer never fails the run
        log.info("onboarding AI draft failed for run %s", run.id)
        return None


def _keyword_industry(text: str) -> str:
    low = text.lower()
    scores = {k: sum(low.count(w) for w in words) for k, words in KEYWORDS.items()}
    best = max(scores, key=lambda k: scores[k])
    return best if scores[best] > 0 else "other"


async def _stage_website(db: AsyncSession, tenant: Tenant, run: OnboardingRun, http=None) -> None:
    url = (run.inputs or {}).get("website_url")
    if url:
        try:
            text = await inp.fetch_website(url, client=http)
            inputs = dict(run.inputs)
            inputs["website_text"] = text
            run.inputs = inputs
            flag_modified(run, "inputs")
        except OnboardingError as exc:
            inputs = dict(run.inputs)
            inputs["warnings"] = [*inputs.get("warnings", []), f"Website: {exc}"]
            run.inputs = inputs
            flag_modified(run, "inputs")
    _done(run, "website")


async def _stage_suggest(db: AsyncSession, tenant: Tenant, run: OnboardingRun) -> None:
    inputs = dict(run.inputs or {})
    if not inputs.get("industry_confirmed"):
        text = " ".join([*inputs.get("answers", {}).values(), inputs.get("website_text", "")])
        keys = ", ".join(PLAYBOOKS)
        drafted = await _ai_json(db, tenant, run,
                                 "Pick the one industry key that fits this business. Reply only with JSON: {\"industry\": \"<key>\"}. "
                                 f"Keys: {keys}.", text[:4000])
        suggestion = (drafted or {}).get("industry") if isinstance((drafted or {}).get("industry"), str) else None
        if suggestion not in PLAYBOOKS:
            suggestion = _keyword_industry(text)
        run.industry_suggested = suggestion
        if run.industry is None:
            run.industry = suggestion
    _done(run, "suggest")


def _owner_answer_for(row: dict, answers: dict) -> str | None:
    """The owner's answer for an FAQ topic row, via its answer_key. None when the topic has no key or the owner did not answer it."""
    key = row.get("answer_key")
    return answers.get(key) if key else None


async def draft_faq_answers(db: AsyncSession, tenant: Tenant, run: OnboardingRun, topics: list[str], now: datetime) -> dict[str, str]:
    """One capped AI call for FAQ answers to `topics`. Every owner answer goes in as context (masked), so drafts stay consistent
    with what the owner said. Topics the model did not answer are left out (never stored as empty)."""
    inputs = dict(run.inputs or {})
    sample = await inp.sample_messages(db, tenant.id, consent=run.consent_chat_history, now=now)
    owner = {k: inp.mask_text(v) for k, v in (inputs.get("answers") or {}).items()}
    user = "\n".join([
        f"Business: {tenant.name}. Industry: {run.industry}.",
        f"Owner answers (the owner's own words, masked; keep your answers consistent with them): {owner}",
        f"Website text: {inputs.get('website_text', '')[:3000]}",
        "Recent chat lines (masked):", *sample[:200],
        f"Write short FAQ answers (max 300 chars each) for these topics: {topics}. "
        "Reply only with JSON: {\"faq\": {\"<topic>\": \"<answer>\"}}. Do not quote customers or invent prices.",
    ])
    data = await _ai_json(db, tenant, run, "You write short, accurate WhatsApp FAQ answers for a small business.", user)
    drafts: dict[str, str] = {}
    for topic, answer in ((data or {}).get("faq") or {}).items():
        if topic in topics and isinstance(answer, str) and answer.strip():
            drafts[topic] = answer.strip()[:300]
    return drafts


async def _stage_sample(db: AsyncSession, tenant: Tenant, run: OnboardingRun, now: datetime) -> None:
    """Drafts FAQ answers for topics the owner did not answer. Past chats (only with consent) are read here, masked, and never stored."""
    inputs = dict(run.inputs or {})
    pb = get_playbook(run.industry or "other")
    answers = inputs.get("answers", {})
    answered = set(answers.keys())
    # Topics the owner answered (through their answer_key) need no AI. Everything else is drafted in ONE call.
    missing = [row["topic"] for row in pb["faq_topics"] if _owner_answer_for(row, answers) is None]
    drafts: dict[str, str] = {}
    if missing:
        drafts = await draft_faq_answers(db, tenant, run, missing, now)
    inputs["ai_faq"] = drafts
    inputs["answered_topics"] = sorted(answered)
    run.inputs = inputs
    flag_modified(run, "inputs")
    _done(run, "sample")


async def retry_faq_drafts(db: AsyncSession, tenant: Tenant, run: OnboardingRun, item: OnboardingItem, now: datetime) -> dict:
    """Retry the FAQ drafts behind a 'faq_retry' item. Creates FAQ items only for topics that got a real answer."""
    topics = [t for t in (item.payload or {}).get("topics", []) if isinstance(t, str)]
    drafts = await draft_faq_answers(db, tenant, run, topics, now)
    created = [t for t in topics if drafts.get(t)]
    for topic in created:
        db.add(_item(run, "faq", {"topic": topic, "answer": drafts[topic]}, "needs_review", "Drafted from your website and answers. Check it.", now))
    inputs = dict(run.inputs or {})
    inputs["ai_faq"] = {**(inputs.get("ai_faq") or {}), **{t: drafts[t] for t in created}}
    run.inputs = inputs
    flag_modified(run, "inputs")
    left = [t for t in topics if t not in created]
    if left:
        item.payload = {"topics": left}
        item.why = "AI couldn't draft these FAQ answers. Retry, or add them under FAQs later."
        flag_modified(item, "payload")
    else:
        item.status = "disabled"
    item.version += 1
    item.updated_at = now
    return {"created": created, "left": left}


def _item(run: OnboardingRun, type_: str, payload: dict, status: str, why: str, now: datetime) -> OnboardingItem:
    if type_ in REVIEW_ALWAYS:
        status = "needs_review"  # price and policy always wait for the owner, whatever else is true
    return OnboardingItem(run_id=run.id, tenant_id=run.tenant_id, type=type_, payload=payload, status=status, why=why[:240],
                          version=1, updated_at=now)


async def _quota_left(db: AsyncSession, tenant: Tenant, key: str, current: int) -> int:
    limit = (await quotas.quotas_for(db, tenant.id)).get(key)
    if limit is None:
        return 10**6
    return max(0, int(limit) - current)


async def _stage_items(db: AsyncSession, tenant: Tenant, run: OnboardingRun, now: datetime) -> None:
    inputs = dict(run.inputs or {})
    pb = get_playbook(run.industry or "other")
    answers = inputs.get("answers", {})
    ai_faq = inputs.get("ai_faq", {})
    # Regenerate from scratch: applied items are kept, everything else is rebuilt.
    await db.execute(delete(OnboardingItem).where(OnboardingItem.run_id == run.id, OnboardingItem.status != "applied"))
    items: list[OnboardingItem] = []

    items.append(_item(run, "agent_settings", {"tone": pb["default_tone"], "language": "English", "instructions": pb["goal"],
                                               "handoff_keywords": ["human", "agent", "call me"]}, "ready",
                       "Tone and goal for your industry; change any of it before go-live.", now))
    for row in pb["faq_topics"]:
        topic = row["topic"]
        owner = _owner_answer_for(row, answers)
        if owner is not None:
            items.append(_item(run, "faq", {"topic": topic, "answer": owner}, "ready", "From your answer.", now))
        elif topic in ai_faq:
            items.append(_item(run, "faq", {"topic": topic, "answer": ai_faq[topic]}, "needs_review",
                               "Drafted from your website and answers. Check it.", now))
    # Topics with no answer and no AI draft get ONE retry item, never FAQ rows with an empty answer (O5).
    unanswered = [row["topic"] for row in pb["faq_topics"] if _owner_answer_for(row, answers) is None and row["topic"] not in ai_faq]
    if unanswered:
        items.append(_item(run, "faq_retry", {"topics": unanswered}, "needs_review",
                           "AI couldn't draft these FAQ answers. Retry, or add them under FAQs later.", now))
    price_rows = inputs.get("upload_rows", [])
    for row in price_rows:
        items.append(_item(run, "price", {"text": row}, "needs_review", "From your price list. Confirm it.", now))
    if not price_rows:
        items.append(_item(run, "price", {"text": answers.get("prices", "")}, "needs_review",
                           "Add your prices, or upload a price list.", now))
    items.append(_item(run, "policy", {"text": answers.get("policy", "")}, "needs_review",
                       "Refund and cancellation wording. Write or confirm it.", now))
    for tpl in pb["templates"]:
        items.append(_item(run, "template", {"name": tpl["name"], "category": tpl["category"], "body": tpl["body"],
                                             "body_examples": tpl["body_examples"], "footer": tpl["footer"]}, "ready",
                           "Industry template. Submitted for Meta approval only when you go live.", now))
    for auto in pb["automations"]:
        items.append(_item(run, "automation", {"name": auto["name"], "trigger": auto["trigger"], "texts": auto["texts"]}, "ready",
                           "Starter reply flow. Saved as a draft.", now))
    for seg in pb["segments"]:
        items.append(_item(run, "segment", {"name": seg["name"], "match": seg["match"], "rules": seg["rules"]}, "ready",
                           "Audience for your first campaigns.", now))
    fc = pb["first_campaign"]
    items.append(_item(run, "first_campaign", dict(fc), "ready", "Sent only after you approve it. Never sent automatically.", now))

    # Plan limits: items that would exceed the plan are kept, marked "won't fit", never dropped silently.
    flows_now = (await db.execute(select(func.count()).select_from(AutomationFlow).where(AutomationFlow.tenant_id == tenant.id))).scalar_one()
    flow_room = await _quota_left(db, tenant, "max_automation_flows", flows_now)
    sources_now = (await db.execute(select(func.count()).select_from(KnowledgeSource).where(KnowledgeSource.tenant_id == tenant.id))).scalar_one()
    knowledge_room = await _quota_left(db, tenant, "max_knowledge_sources", sources_now)
    for item in items:
        if item.type == "automation":
            if flow_room <= 0:
                item.status = "wont_fit"
                item.why = "Won't fit your plan: automation flow limit reached."
            flow_room -= 1 if flow_room > 0 else 0
        if item.type in {"faq", "price", "policy"} and item.status != "wont_fit":
            if knowledge_room <= 0:
                item.status = "wont_fit"
                item.why = "Won't fit your plan: knowledge source limit reached."
            knowledge_room -= 1 if knowledge_room > 0 else 0
    db.add_all(items)
    _done(run, "items")


async def run_stage(db: AsyncSession, run: OnboardingRun, *, now: datetime | None = None, http=None) -> str | None:
    """Run the next unfinished stage and commit. Returns the stage name, or None when the run has nothing left to do."""
    tenant = await db.get(Tenant, run.tenant_id)
    stage = _pending_stage(run)
    if tenant is None or stage is None:
        return None
    now = now or datetime.now(timezone.utc)
    run.status = "running"
    run.updated_at = now
    if stage == "website":
        await _stage_website(db, tenant, run, http=http)
    elif stage == "suggest":
        await _stage_suggest(db, tenant, run)
    elif stage == "sample":
        await _stage_sample(db, tenant, run, now)
    elif stage == "items":
        await _stage_items(db, tenant, run, now)
    run.progress = int(100 * len((run.inputs or {}).get("stages_done", [])) / len(STAGES))
    if _pending_stage(run) is None:
        run.status = "ready"
        run.finished_at = now
        inputs = dict(run.inputs or {})
        for key in ("website_text", "ai_faq", "upload_rows"):
            inputs.pop(key, None)  # drafts and site text are not kept after generation
        run.inputs = inputs
        flag_modified(run, "inputs")
    await db.commit()
    return stage


async def run_due(session_factory) -> int:
    """Scheduler pass: one stage per active run, for tenants whose plan includes the feature. Failures are recorded, not raised."""
    done = 0
    async with session_factory() as db:
        ids = (await db.execute(select(OnboardingRun.id).where(OnboardingRun.status.in_(("queued", "running"))).limit(20))).scalars().all()
    for run_id in ids:
        async with session_factory() as db:
            run = await db.get(OnboardingRun, run_id)
            if run is None:
                continue
            tenant = await db.get(Tenant, run.tenant_id)
            if tenant is None or not await entitlements.has_feature(db, tenant, FEATURE):
                continue
            try:
                if await run_stage(db, run):
                    done += 1
            except Exception as exc:  # noqa: BLE001
                log.exception("onboarding run %s failed", run_id)
                await db.rollback()
                run = await db.get(OnboardingRun, run_id)
                if run is not None:
                    run.status = "failed"
                    run.error = "Setup stopped on an unexpected error. Use Retry to try again."
                    await db.commit()
    return done


def retry(run: OnboardingRun) -> None:
    """A failed run goes back to the queue. Finished stages stay finished."""
    if run.status == "failed":
        run.status = "queued"
        run.error = None


async def set_industry(db: AsyncSession, tenant: Tenant, run: OnboardingRun, industry: str) -> None:
    """Owner confirms or changes the industry. The industry-dependent stages run again (sample and items), so drafts match it.
    Applied items are kept by the items stage."""
    if industry not in PLAYBOOKS:
        raise OnboardingError("Choose one of the listed industries.")
    inputs = dict(run.inputs or {})
    inputs["industry_confirmed"] = True
    inputs["stages_done"] = [s for s in inputs.get("stages_done", []) if s in ("website", "suggest")]
    run.inputs = inputs
    flag_modified(run, "inputs")
    run.industry = industry
    run.status = "queued"
    run.finished_at = None
