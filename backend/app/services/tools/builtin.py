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

from app.models.broadcast import Broadcast
from app.models.tenant import Tenant
from app.models.template import WhatsAppTemplate
from app.models.whatsapp_account import WhatsAppAccount
from app.services import broadcasts, quotas, roi, template_autopilot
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
    # Same check the create route makes; monthly_recipient_count excludes drafts, so this campaign is counted once.
    await quotas.enforce(db, tenant.id, "max_broadcast_recipients_per_month", await broadcasts.monthly_recipient_count(db, tenant.id),
                         b.total_recipients, label="broadcast recipients per month")
    b.status, b.scheduled_at = "sending", None
    return {"broadcast_id": str(b.id), "status": "sending", "recipients": b.total_recipients}


async def _describe_send(db: AsyncSession, tenant: Tenant, a: BroadcastId) -> tuple[str, str | None]:
    b = await _broadcast(db, tenant, a.broadcast_id)
    return (f"Send campaign '{b.name}' to {b.total_recipients} contacts now.",
            f"About {b.total_recipients} WhatsApp messages, billed by Meta")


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
