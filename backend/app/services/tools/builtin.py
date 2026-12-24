"""The built-in tools. Each one wraps an existing service; none of those services change behaviour."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import HTTPException  # noqa: F401  (raised by quotas.enforce, caught by the executor)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.broadcast import Broadcast, BroadcastRecipient
from app.models.contact import Contact
from app.models.tenant import Tenant
from app.models.template import WhatsAppTemplate
from app.models.whatsapp_account import WhatsAppAccount
from app.services import broadcasts, quotas, roi, send_eligibility, template_autopilot
from app.services.tools.core import ToolError, ToolSpec, register
from app.services.whatsapp import templates as svc
from app.services.whatsapp.graph import GraphError
from app.services.whatsapp.templates import TemplateValidationError, validate_template


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RoiArgs(Strict):
    days: int = Field(30, ge=1, le=366)


class TemplateFilter(Strict):
    status: Literal["draft", "pending", "approved", "rejected", "paused", "disabled"] | None = None
    limit: int = Field(20, ge=1, le=50)


class TemplateId(Strict):
    template_id: uuid.UUID


class BroadcastList(Strict):
    limit: int = Field(20, ge=1, le=50)


class DraftArgs(Strict):
    goal: str = Field(min_length=5, max_length=900)
    language: Literal["en", "hi", "hinglish"] = "hinglish"
    category_hint: Literal["MARKETING", "UTILITY"] | None = None
    meta_language: str = Field("en", min_length=2, max_length=8)
    rewrite_of: uuid.UUID | None = None
    name: str | None = Field(None, max_length=60)


class BroadcastId(Strict):
    broadcast_id: uuid.UUID


async def _template(db: AsyncSession, tenant: Tenant, template_id: uuid.UUID) -> WhatsAppTemplate:
    tpl = (await db.execute(select(WhatsAppTemplate).where(WhatsAppTemplate.id == template_id, WhatsAppTemplate.tenant_id == tenant.id,
                                                            WhatsAppTemplate.is_deleted.is_(False)))).scalar_one_or_none()
    if tpl is None:
        raise ToolError("not_found", "That template does not exist.")
    return tpl


async def _broadcast(db: AsyncSession, tenant: Tenant, broadcast_id: uuid.UUID) -> Broadcast:
    b = (await db.execute(select(Broadcast).where(Broadcast.id == broadcast_id, Broadcast.tenant_id == tenant.id))).scalar_one_or_none()
    if b is None:
        raise ToolError("not_found", "That campaign does not exist.")
    return b


def _jsonable(data: dict) -> dict:
    return json.loads(json.dumps(data, default=str))


# ---- read ---------------------------------------------------------------------------------------------------------------

async def _roi(db: AsyncSession, tenant: Tenant, a: RoiArgs) -> dict:
    _, end = roi.window_for(tenant, datetime.now(timezone.utc))
    start = end - timedelta(days=a.days - 1)
    return _jsonable(await roi.summary(db, tenant, start, end))


async def _list_templates(db: AsyncSession, tenant: Tenant, a: TemplateFilter) -> dict:
    q = select(WhatsAppTemplate).where(WhatsAppTemplate.tenant_id == tenant.id, WhatsAppTemplate.is_deleted.is_(False))
    if a.status:
        q = q.where(WhatsAppTemplate.status == a.status)
    rows = (await db.execute(q.order_by(WhatsAppTemplate.created_at.desc()).limit(a.limit))).scalars().all()
    return {"items": [{"template_id": str(t.id), "name": t.name, "language": t.language, "category": t.category, "status": t.status,
                       "rejection_reason": t.meta_rejection_reason} for t in rows]}


async def _get_template(db: AsyncSession, tenant: Tenant, a: TemplateId) -> dict:
    t = await _template(db, tenant, a.template_id)
    return {"template_id": str(t.id), "name": t.name, "language": t.language, "category": t.category, "status": t.status,
            "body": t.body, "footer": t.footer, "body_examples": t.body_examples or [], "rejection_reason": t.meta_rejection_reason}


async def _list_broadcasts(db: AsyncSession, tenant: Tenant, a: BroadcastList) -> dict:
    rows = (await db.execute(select(Broadcast).where(Broadcast.tenant_id == tenant.id).order_by(Broadcast.created_at.desc()).limit(a.limit))).scalars().all()
    return {"items": [{"broadcast_id": str(b.id), "name": b.name, "status": b.status, "recipients": b.total_recipients,
                       "created_at": b.created_at.isoformat() if b.created_at else None} for b in rows]}


# ---- write (no message is sent) ------------------------------------------------------------------------------------------

async def _draft_template(db: AsyncSession, tenant: Tenant, a: DraftArgs) -> dict:
    goal = a.goal
    if a.rewrite_of is not None:
        original = await _template(db, tenant, a.rewrite_of)
        a.category_hint = a.category_hint or original.category  # a rewrite keeps the original category
    try:
        d = await template_autopilot.generate(db, tenant, goal, a.language, a.category_hint)
    except template_autopilot.DraftError as exc:
        raise ToolError("draft_failed", str(exc))
    name = await template_autopilot.unique_name(db, tenant.id, a.meta_language, a.name or d["name"])
    try:
        validate_template(name=name, category=d["category"], body=d["body"], header_type="none", header_text=None, footer=d["footer"],
                          buttons=[], body_examples=d["body_examples"], header_example=None)
    except TemplateValidationError as exc:
        raise ToolError("invalid_template", str(exc))
    await quotas.enforce_template_create(db, tenant.id)
    t = WhatsAppTemplate(tenant_id=tenant.id, name=name, language=a.meta_language, category=d["category"], body=d["body"],
                         header_type="none", footer=d["footer"], buttons=[], body_examples=d["body_examples"], components=[], status="draft")
    db.add(t)
    await db.flush()
    return {"template_id": str(t.id), "name": name, "language": a.meta_language, "category": d["category"], "body": d["body"],
            "footer": d["footer"], "body_examples": d["body_examples"], "status": "draft"}


async def _submit_template(db: AsyncSession, tenant: Tenant, a: TemplateId) -> dict:
    t = await _template(db, tenant, a.template_id)
    account = (await db.execute(select(WhatsAppAccount).where(WhatsAppAccount.tenant_id == tenant.id, WhatsAppAccount.status == "connected")
                                .order_by(WhatsAppAccount.created_at))).scalars().first()
    if account is None:
        raise ToolError("no_account", "Connect a WhatsApp number before submitting a template.")
    t.account_id = t.account_id or account.id
    try:
        await svc.submit_template(db, account, t)
    except GraphError as exc:
        raise ToolError("meta_error", f"Meta did not accept the template: {exc.message}")
    return {"template_id": str(t.id), "name": t.name, "status": t.status}


async def _describe_submit(db: AsyncSession, tenant: Tenant, a: TemplateId) -> tuple[str, str | None]:
    t = await _template(db, tenant, a.template_id)
    return f"Send template '{t.name}' to WhatsApp for Meta's review. Nothing reaches customers until it is approved.", None


# ---- costly (sends to customers) ----------------------------------------------------------------------------------------

async def _send_broadcast(db: AsyncSession, tenant: Tenant, a: BroadcastId) -> dict:
    b = await _broadcast(db, tenant, a.broadcast_id)
    if b.status not in {"draft", "scheduled"}:
        raise ToolError("not_sendable", f"This campaign is already {b.status}.")
    c = await send_eligibility.classify(db, tenant, b.id)
    for rid in c["opted_out"] + c["no_opt_in"]:  # skipped recipients are kept in the list, marked, and never sent to
        rec = await db.get(BroadcastRecipient, rid)
        rec.status = "skipped"
        rec.error = "Opted out" if rid in c["opted_out"] else "No WhatsApp opt-in"
    has_rows = bool(c["eligible"] or c["opted_out"] or c["no_opt_in"])
    if has_rows and not c["eligible"]:
        raise ToolError("no_eligible", "Nobody in this audience can receive it: all were opted out or have no opt-in.")
    if has_rows:  # a campaign with no recipient rows has nothing to filter, so it keeps its existing total (see docs/PHASE2B_PRO.md)
        b.total_recipients = len(c["eligible"])
    # Same check the create route makes; monthly_recipient_count excludes drafts, so this campaign is counted once.
    await quotas.enforce(db, tenant.id, "max_broadcast_recipients_per_month", await broadcasts.monthly_recipient_count(db, tenant.id),
                         b.total_recipients, label="broadcast recipients per month")
    b.status, b.scheduled_at = "sending", None
    return {"broadcast_id": str(b.id), "status": "sending", "recipients": b.total_recipients,
            "skipped": len(c["opted_out"]) + len(c["no_opt_in"])}


async def _describe_send(db: AsyncSession, tenant: Tenant, a: BroadcastId) -> tuple[str, str | None]:
    b = await _broadcast(db, tenant, a.broadcast_id)
    c = await send_eligibility.classify(db, tenant, b.id)
    return send_eligibility.describe(b.name, c), f"About {len(c['eligible'])} WhatsApp messages, billed by Meta"


def _start_after_commit(data: dict) -> None:
    broadcasts.start_in_background(uuid.UUID(data["broadcast_id"]))


register(ToolSpec("get_roi_summary", "Funnel, money collected, deals won and AI impact for the last N days.", "read", RoiArgs, _roi,
                  feature="roi_dashboard"))
register(ToolSpec("list_templates", "List WhatsApp templates, optionally by status, with rejection reasons.", "read", TemplateFilter, _list_templates))
register(ToolSpec("get_template", "One template's text, status and rejection reason.", "read", TemplateId, _get_template))
register(ToolSpec("list_broadcasts", "Recent campaigns with their status and recipient count.", "read", BroadcastList, _list_broadcasts))
register(ToolSpec("draft_template", "Write a template draft from a goal. Saved as a draft; never submitted or sent.", "write", DraftArgs,
                  _draft_template, feature="template_autopilot"))
register(ToolSpec("submit_template", "Submit a saved template to Meta for review.", "write", TemplateId, _submit_template,
                  feature="template_autopilot", min_role="admin", describe=_describe_submit))
register(ToolSpec("send_broadcast", "Send a campaign to its audience now. Needs approval.", "costly", BroadcastId, _send_broadcast,
                  min_role="admin", describe=_describe_send, after_commit=_start_after_commit))


# ---- Phase 2B: segments, AI settings, knowledge and broadcast drafts -------------------------------------------------------

from sqlalchemy import func, or_  # noqa: E402
from sqlalchemy.orm.attributes import flag_modified  # noqa: E402

from app.models.segment import Segment  # noqa: E402
from app.services import segments as seg_svc  # noqa: E402
from app.services.ai import knowledge  # noqa: E402

MAX_RULES = 20


class SegmentFilters(Strict):
    match: Literal["all", "any"] = "all"
    rules: list[dict] = Field(default_factory=list, max_length=MAX_RULES)


class ListSegments(Strict):
    limit: int = Field(50, ge=1, le=100)


class PreviewSegment(Strict):
    segment_id: uuid.UUID | None = None
    match: Literal["all", "any"] = "all"
    rules: list[dict] = Field(default_factory=list, max_length=MAX_RULES)


class CreateSegment(Strict):
    name: str = Field(min_length=1, max_length=200)
    match: Literal["all", "any"] = "all"
    rules: list[dict] = Field(default_factory=list, max_length=MAX_RULES)


class AiSettingsUpdate(Strict):
    tone: str | None = Field(None, min_length=1, max_length=120)
    language: str | None = Field(None, max_length=60)
    instructions: str | None = Field(None, max_length=3000)
    handoff_keywords: list[str] | None = Field(None, max_length=30)


class KnowledgeText(Strict):
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=20000)


class BroadcastDraft(Strict):
    name: str = Field(min_length=1, max_length=200)
    template_id: uuid.UUID
    audience_type: Literal["all_contacts", "segment", "tag"] = "all_contacts"
    segment_id: uuid.UUID | None = None
    tag: str | None = Field(None, max_length=60)
    variable_mapping: dict = Field(default_factory=dict)


def _first_name(raw: str | None) -> str | None:
    name = (raw or "").strip()
    if not name or name[0] in "+0123456789" or "@" in name:
        return None
    return name.split()[0][:30]


async def _list_segments(db: AsyncSession, tenant: Tenant, a: ListSegments) -> dict:
    rows = (await db.execute(select(Segment).where(Segment.tenant_id == tenant.id).order_by(Segment.created_at.desc()).limit(a.limit))).scalars().all()
    return {"items": [{"segment_id": str(s.id), "name": s.name, "match": (s.filters or {}).get("match", "all"),
                       "rules": len((s.filters or {}).get("rules", []))} for s in rows]}


async def _filters_for(db: AsyncSession, tenant: Tenant, a: PreviewSegment | CreateSegment) -> dict:
    filters = {"match": a.match, "rules": a.rules}
    try:
        seg_svc.validate_filters(filters)
    except seg_svc.SegmentError as exc:
        raise ToolError("invalid_filters", str(exc))
    return filters


async def _preview_segment(db: AsyncSession, tenant: Tenant, a: PreviewSegment) -> dict:
    filters = await _filters_for(db, tenant, a)
    if a.segment_id is not None:
        seg = (await db.execute(select(Segment).where(Segment.id == a.segment_id, Segment.tenant_id == tenant.id))).scalar_one_or_none()
        if seg is None:
            raise ToolError("not_found", "That segment does not exist.")
        filters = seg.filters
    count = await seg_svc.count_matching(db, tenant.id, filters)
    cond = seg_svc.build_filter(tenant.id, filters)
    names = (await db.execute(select(Contact.name).where(cond, func.coalesce(Contact.opted_out, False).is_(False))
                              .order_by(Contact.created_at.desc()).limit(50))).scalars().all()
    firsts: list[str] = []
    for raw in names:
        first = _first_name(raw)
        if first and first not in firsts:
            firsts.append(first)
        if len(firsts) == 5:
            break
    return {"count": count, "sample_first_names": firsts}  # no phone numbers leave this tool


async def _create_segment(db: AsyncSession, tenant: Tenant, a: CreateSegment) -> dict:
    filters = await _filters_for(db, tenant, a)
    seg = Segment(tenant_id=tenant.id, name=a.name.strip(), filters=filters)
    db.add(seg)
    await db.flush()
    return {"segment_id": str(seg.id), "name": seg.name}


async def _get_ai_settings(db: AsyncSession, tenant: Tenant, _: BaseModel) -> dict:
    ai = (tenant.settings or {}).get("ai") or {}
    return {"enabled": bool(ai.get("enabled")), "agent_type": ai.get("agent_type", "support"), "tone": ai.get("tone", ""),
            "language": ai.get("language", ""), "instructions": ai.get("instructions", ""),
            "handoff_keywords": ai.get("handoff_keywords", []), "has_own_key": bool(ai.get("api_key_enc"))}


async def _update_ai_settings(db: AsyncSession, tenant: Tenant, a: AiSettingsUpdate) -> dict:
    """Only the four text settings. Never turns the agent on or off, and never touches the key or the plan."""
    ai = dict((tenant.settings or {}).get("ai") or {})
    changed = a.model_dump(exclude_none=True)
    if "handoff_keywords" in changed:
        changed["handoff_keywords"] = [k.strip()[:60] for k in changed["handoff_keywords"] if k.strip()]
    ai.update(changed)
    tenant.settings = {**(tenant.settings or {}), "ai": ai}
    flag_modified(tenant, "settings")
    return {"updated": sorted(changed)}


async def _add_knowledge_text(db: AsyncSession, tenant: Tenant, a: KnowledgeText) -> dict:
    await quotas.enforce(db, tenant.id, "max_knowledge_sources", await knowledge.count_sources(db, tenant.id), 1, label="knowledge sources")
    src = await knowledge.add_text(db, tenant.id, a.title, a.content)
    return {"source_id": str(src.id), "title": src.title, "status": src.status}


async def _create_broadcast_draft(db: AsyncSession, tenant: Tenant, a: BroadcastDraft) -> dict:
    """A draft campaign. Nothing is sent; sending is a separate costly tool that needs approval."""
    tpl = (await db.execute(select(WhatsAppTemplate).where(WhatsAppTemplate.id == a.template_id, WhatsAppTemplate.tenant_id == tenant.id,
                                                            WhatsAppTemplate.is_deleted.is_(False)))).scalar_one_or_none()
    if tpl is None:
        raise ToolError("not_found", "That template does not exist.")
    if tpl.status != "approved":
        raise ToolError("template_not_approved", f"Only approved templates can be broadcast (this one is {tpl.status}).")
    account = (await db.execute(select(WhatsAppAccount).where(WhatsAppAccount.tenant_id == tenant.id, WhatsAppAccount.status == "connected")
                                .order_by(WhatsAppAccount.created_at))).scalars().first()
    if account is None:
        raise ToolError("no_account", "Connect a WhatsApp number before creating a campaign.")
    if a.audience_type == "segment":
        if a.segment_id is None:
            raise ToolError("invalid_audience", "Choose a segment for this audience.")
        audience = {"type": "segment", "segment_id": str(a.segment_id)}
    elif a.audience_type == "tag":
        if not a.tag:
            raise ToolError("invalid_audience", "Choose a tag for this audience.")
        audience = {"type": "tag", "tag": a.tag}
    else:
        audience = {"type": "all_contacts"}
    b = Broadcast(tenant_id=tenant.id, template_id=tpl.id, account_id=account.id, name=a.name.strip(), status="draft", audience=audience,
                  variable_mapping=a.variable_mapping)
    db.add(b)
    await db.flush()
    default_cc = str((tenant.settings or {}).get("default_country_code", ""))
    try:
        await broadcasts.create_recipients(db, b, tpl, default_cc)
    except broadcasts.BroadcastError as exc:
        raise ToolError("invalid_audience", str(exc))
    await quotas.enforce(db, tenant.id, "max_broadcast_recipients_per_month", await broadcasts.monthly_recipient_count(db, tenant.id),
                         b.total_recipients, label="broadcast recipients per month")
    return {"broadcast_id": str(b.id), "name": b.name, "status": b.status, "recipients": b.total_recipients}


register(ToolSpec("list_segments", "Saved audience segments with their rule count.", "read", ListSegments, _list_segments))
register(ToolSpec("preview_segment", "How many contacts match a segment or rules, and up to 5 first names (no phone numbers).", "read",
                  PreviewSegment, _preview_segment))
register(ToolSpec("create_segment", "Save an audience segment from rules.", "write", CreateSegment, _create_segment))
register(ToolSpec("get_ai_agent_settings", "The AI agent's tone, language, instructions and handoff keywords.", "read", Strict, _get_ai_settings))
register(ToolSpec("update_ai_agent_settings", "Change the AI agent's tone, language, instructions or handoff keywords. Does not switch it on or off.",
                  "write", AiSettingsUpdate, _update_ai_settings, min_role="admin"))
register(ToolSpec("add_knowledge_text", "Add a text note to the AI's knowledge base (counts toward the plan's source limit).", "write",
                  KnowledgeText, _add_knowledge_text, min_role="admin"))
register(ToolSpec("create_broadcast_draft", "Create a draft campaign from an approved template and an audience. Never sends.", "write",
                  BroadcastDraft, _create_broadcast_draft, min_role="admin"))


# ---- Phase 2B: onboarding drafts (gated by the `playbooks` feature) -------------------------------------------------------

from app.models.automation_flow import AutomationFlow  # noqa: E402
from app.services.automation import flow_engine  # noqa: E402
from app.services.playbooks import flow_graph  # noqa: E402


class AutomationDraft(Strict):
    name: str = Field(min_length=1, max_length=200)
    texts: list[str] = Field(min_length=1, max_length=10)
    trigger: Literal["incoming_message", "keyword"] = "incoming_message"


class TemplateDraft(Strict):
    name: str = Field(min_length=1, max_length=200)
    category: Literal["UTILITY", "MARKETING"]
    body: str = Field(min_length=1, max_length=1024)
    body_examples: list[str] = Field(default_factory=list, max_length=10)
    footer: str | None = Field(None, max_length=60)


async def _create_automation_draft(db: AsyncSession, tenant: Tenant, a: AutomationDraft) -> dict:
    """A draft flow built from text messages only. Never published or switched on by this tool. Same name returns the existing flow."""
    name = a.name.strip()
    existing = (await db.execute(select(AutomationFlow).where(AutomationFlow.tenant_id == tenant.id, AutomationFlow.name == name))).scalars().first()
    if existing is not None:
        return {"flow_id": str(existing.id), "name": existing.name, "status": existing.status, "existing": True}
    total = (await db.execute(select(func.count()).select_from(AutomationFlow).where(AutomationFlow.tenant_id == tenant.id))).scalar_one()
    await quotas.enforce(db, tenant.id, "max_automation_flows", total, label="automation flows")
    graph = flow_graph(a.texts)
    errors = flow_engine.validate_graph(graph)
    if errors:
        raise ToolError("invalid_flow", errors[0])
    f = AutomationFlow(tenant_id=tenant.id, name=name, trigger_type=a.trigger, status="draft", graph=graph)
    db.add(f)
    await db.flush()
    return {"flow_id": str(f.id), "name": name, "status": "draft", "existing": False}


async def _create_template_draft(db: AsyncSession, tenant: Tenant, a: TemplateDraft) -> dict:
    """A WhatsApp template saved as a draft. Never submitted here. Same name and language returns the existing template."""
    name = a.name.strip().lower()
    existing = (await db.execute(select(WhatsAppTemplate).where(WhatsAppTemplate.tenant_id == tenant.id, WhatsAppTemplate.name == name,
                                                                WhatsAppTemplate.language == "en"))).scalars().first()
    if existing is not None and not existing.is_deleted:
        return {"template_id": str(existing.id), "name": existing.name, "status": existing.status, "existing": True}
    problems = template_autopilot.check_draft(category=a.category, body=a.body, body_examples=a.body_examples, footer=a.footer)
    if problems:
        raise ToolError("invalid_template", problems[0])
    try:
        validate_template(name=name, category=a.category, body=a.body, header_type="none", header_text=None, footer=a.footer,
                          buttons=[], body_examples=a.body_examples, header_example=None)
    except TemplateValidationError as exc:
        raise ToolError("invalid_template", str(exc))
    await quotas.enforce_template_create(db, tenant.id)
    t = WhatsAppTemplate(tenant_id=tenant.id, name=name, language="en", category=a.category, body=a.body, header_type="none",
                         footer=a.footer, buttons=[], body_examples=a.body_examples, components=[], status="draft")
    db.add(t)
    await db.flush()
    return {"template_id": str(t.id), "name": name, "status": "draft", "existing": False}


register(ToolSpec("create_automation_draft", "Save a draft automation from text messages. Never switched on by this tool.", "write",
                  AutomationDraft, _create_automation_draft, feature="playbooks", min_role="admin"))
register(ToolSpec("create_template_draft", "Save a WhatsApp template as a draft (not submitted). Same name returns the existing draft.",
                  "write", TemplateDraft, _create_template_draft, feature="playbooks", min_role="admin"))

# Phase 3A: the revenue autopilot's run_play tool (registered here so the executor has it at startup).
from app.services.revenue_autopilot import tool as _revenue_autopilot_tool  # noqa: E402,F401

