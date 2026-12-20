"""AI tools layer and template autopilot routes. Every route is gated by the `template_autopilot` feature key."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import Ctx, get_db, require_manager, require_writer
from app.models.ai_action import AiActionLog, AiPendingAction
from app.models.tenant import Tenant
from app.services import entitlements, template_autopilot
from app.services.tools import Actor, ToolResult, approve, execute, reject

router = APIRouter(tags=["ai-actions"], dependencies=[Depends(entitlements.require_feature("template_autopilot"))])


def _out(r: ToolResult) -> dict:
    return {"ok": r.ok, "status": r.status, "message": r.message, "error_code": r.error_code, "data": r.data,
            "approval_id": str(r.approval_id) if r.approval_id else None}


def _status_for(r: ToolResult) -> int:
    if r.ok:
        return 200
    return 404 if r.error_code == "not_found" else 409


def _actor(ctx: Ctx) -> Actor:
    return Actor(type="user", user_id=ctx.user_id, role=ctx.role)


async def _tenant(db: AsyncSession, ctx: Ctx) -> Tenant:
    return await db.get(Tenant, ctx.tenant_id)


@router.get("/ai-actions/pending")
async def pending(ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    rows = (await db.execute(select(AiPendingAction).where(AiPendingAction.tenant_id == ctx.tenant_id, AiPendingAction.status == "pending")
                             .order_by(AiPendingAction.created_at.desc()).limit(50))).scalars().all()
    return {"items": [{"id": str(r.id), "tool": r.tool, "summary": r.summary, "estimated_cost": r.estimated_cost,
                       "created_at": r.created_at.isoformat() if r.created_at else None, "expires_at": r.expires_at.isoformat()} for r in rows]}


@router.post("/ai-actions/{approval_id}/approve")
async def approve_action(approval_id: uuid.UUID, ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    r = await approve(db, tenant, approval_id, _actor(ctx))
    if not r.ok:
        raise HTTPException(status_code=_status_for(r), detail={"error": r.message, "code": r.error_code})
    return _out(r)


@router.post("/ai-actions/{approval_id}/reject")
async def reject_action(approval_id: uuid.UUID, ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    r = await reject(db, tenant, approval_id, _actor(ctx))
    if not r.ok:
        raise HTTPException(status_code=_status_for(r), detail={"error": r.message, "code": r.error_code})
    return _out(r)


@router.get("/ai-actions/log")
async def action_log(limit: int = Query(50, ge=1, le=200), ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    rows = (await db.execute(select(AiActionLog).where(AiActionLog.tenant_id == ctx.tenant_id)
                             .order_by(AiActionLog.created_at.desc()).limit(limit))).scalars().all()
    return {"items": [{"id": str(r.id), "actor_type": r.actor_type, "tool": r.tool, "args": r.args, "status": r.status,
                       "error_code": r.error_code, "approval_id": str(r.approval_id) if r.approval_id else None,
                       "created_at": r.created_at.isoformat()} for r in rows]}


# ---- template autopilot -----------------------------------------------------------------------------------------------

autopilot = APIRouter(tags=["template-autopilot"], dependencies=[Depends(entitlements.require_feature("template_autopilot"))])


class DraftIn(BaseModel):
    goal: str = Field(min_length=5, max_length=900)
    language: Literal["en", "hi", "hinglish"] = "hinglish"
    category_hint: Literal["MARKETING", "UTILITY"] | None = None


class SettingsIn(BaseModel):
    mode: Literal["ask", "auto"]


@autopilot.post("/templates/autopilot/draft")
async def draft(body: DraftIn, ctx: Ctx = Depends(require_writer), db: AsyncSession = Depends(get_db)) -> dict:
    """AI draft from a goal. Saved as a draft only; it is never submitted or sent."""
    tenant = await _tenant(db, ctx)
    r = await execute(db, tenant, _actor(ctx), "draft_template", body.model_dump(exclude_none=True))
    if not r.ok:
        raise HTTPException(status_code=_status_for(r), detail={"error": r.message, "code": r.error_code})
    return _out(r)


@autopilot.get("/templates/autopilot/settings")
async def get_settings(ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    ta = template_autopilot.settings_of(tenant)
    return {"mode": ta.get("mode", "ask"), "max_attempts_per_template": template_autopilot.MAX_ATTEMPTS_PER_TEMPLATE,
            "max_per_day": template_autopilot.MAX_PER_TENANT_PER_DAY, "used_today": ta.get("today", 0) if ta.get("day") == _today() else 0}


@autopilot.put("/templates/autopilot/settings")
async def save_settings(body: SettingsIn, ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    ta = template_autopilot.settings_of(tenant)
    ta["mode"] = body.mode
    template_autopilot._save_settings(tenant, ta)
    flag_modified(tenant, "settings")
    await db.commit()
    return {"mode": body.mode}


def _today() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).date().isoformat()
