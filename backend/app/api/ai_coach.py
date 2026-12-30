"""AI coach routes (Phase 3B). Every route needs the `ai_coach` feature (402 otherwise) and a manager.

Accepting a suggestion runs the add_knowledge_text tool through the tools executor as the signed-in owner, so the workspace's
knowledge-source limit applies. A suggestion that is only drafted, edited or dismissed never touches the knowledge base.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import Ctx, get_db, require_manager
from app.models.coach import CoachReport, CoachSuggestion
from app.models.tenant import Tenant
from app.services import ai_coach, entitlements, team_hub
from app.services.tools import Actor, execute

router = APIRouter(prefix="/ai-coach", tags=["ai-coach"], dependencies=[Depends(entitlements.require_feature(ai_coach.FEATURE))])


class SuggestionPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=120)
    content: str | None = Field(None, min_length=1, max_length=20000)


async def _tenant(db, ctx: Ctx) -> Tenant:
    tenant = await db.get(Tenant, ctx.tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail={"error": "Workspace not found."})
    return tenant


def _report_out(r: CoachReport, suggestions: list[CoachSuggestion] | None = None) -> dict:
    out = {"id": str(r.id), "week_start": r.week_start.isoformat(), "created_at": r.created_at.isoformat() if r.created_at else None, "data": r.data}
    if suggestions is not None:
        out["suggestions"] = [_sugg_out(s) for s in suggestions]
    return out


def _sugg_out(s: CoachSuggestion) -> dict:
    return {"id": str(s.id), "status": s.status, "title": (s.payload or {}).get("title"), "content": (s.payload or {}).get("content"),
            "question": (s.payload or {}).get("question"), "count": (s.payload or {}).get("count"),
            "decided_at": s.decided_at.isoformat() if s.decided_at else None}


async def _suggestion(db, tenant: Tenant, sid: uuid.UUID) -> CoachSuggestion:
    s = (await db.execute(select(CoachSuggestion).where(CoachSuggestion.id == sid, CoachSuggestion.tenant_id == tenant.id))).scalar_one_or_none()
    if s is None:
        raise HTTPException(status_code=404, detail={"error": "That suggestion does not exist."})
    return s


@router.get("/guards")
async def guards(ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    """Guard replies in the last 7 days: out-of-scope refusals, health handoffs, blocked output and blocked commerce."""
    tenant = await _tenant(db, ctx)
    return await ai_coach.guard_counts(db, tenant, ai_coach.utcnow())


@router.get("/reports/latest")
async def latest(ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    report = (await db.execute(select(CoachReport).where(CoachReport.tenant_id == tenant.id).order_by(CoachReport.week_start.desc()).limit(1))).scalar_one_or_none()
    if report is None:
        return {"report": None}
    sugg = (await db.execute(select(CoachSuggestion).where(CoachSuggestion.report_id == report.id).order_by(CoachSuggestion.created_at))).scalars().all()
    return {"report": _report_out(report, list(sugg))}


@router.get("/reports")
async def list_reports(ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    rows = (await db.execute(select(CoachReport).where(CoachReport.tenant_id == tenant.id).order_by(CoachReport.week_start.desc()).limit(12))).scalars().all()
    return {"items": [{"id": str(r.id), "week_start": r.week_start.isoformat(), "flagged_replies": (r.data or {}).get("flagged_replies", 0)} for r in rows]}


@router.post("/run")
async def run_now(ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    """Build this week's report now, if it does not exist yet. The weekly job does the same on Monday."""
    tenant = await _tenant(db, ctx)
    now = datetime.now(timezone.utc)
    local = now.astimezone(team_hub.tenant_tz(tenant))
    if await ai_coach.report_for_week(db, tenant, ai_coach.week_start(local)) is not None:
        raise HTTPException(status_code=409, detail={"error": "This week's report already exists. The next one is made on Monday.", "code": "already_this_week"})
    report = await ai_coach.generate(db, tenant, now)
    sugg = (await db.execute(select(CoachSuggestion).where(CoachSuggestion.report_id == report.id).order_by(CoachSuggestion.created_at))).scalars().all()
    return {"report": _report_out(report, list(sugg))}


@router.patch("/suggestions/{sid}")
async def edit_suggestion(sid: uuid.UUID, body: SuggestionPatch, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    s = await _suggestion(db, tenant, sid)
    if s.status != "draft":
        raise HTTPException(status_code=409, detail={"error": "This suggestion was already decided.", "code": "already_decided"})
    payload = dict(s.payload or {})
    if body.title is not None:
        payload["title"] = body.title.strip()
    if body.content is not None:
        payload["content"] = body.content.strip()
    s.payload = payload
    from sqlalchemy.orm.attributes import flag_modified
    flag_modified(s, "payload")
    await db.commit()
    return _sugg_out(s)


@router.post("/suggestions/{sid}/accept")
async def accept(sid: uuid.UUID, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    """Add the (possibly edited) suggestion to the AI's knowledge base through the tools executor."""
    tenant = await _tenant(db, ctx)
    s = await _suggestion(db, tenant, sid)
    if s.status != "draft":
        raise HTTPException(status_code=409, detail={"error": "This suggestion was already decided.", "code": "already_decided"})
    payload = s.payload or {}
    res = await execute(db, tenant, Actor("user", ctx.user_id, ctx.role), "add_knowledge_text",
                        {"title": payload.get("title") or "FAQ", "content": payload.get("content") or ""})
    if not res.ok:
        await db.rollback()
        raise HTTPException(status_code=409, detail={"error": res.message, "code": res.error_code})
    s.status = "accepted"
    s.decided_by = ctx.user_id
    s.decided_at = datetime.now(timezone.utc)
    await db.commit()
    return {**_sugg_out(s), "knowledge": res.data}


@router.post("/suggestions/{sid}/dismiss")
async def dismiss(sid: uuid.UUID, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    s = await _suggestion(db, tenant, sid)
    if s.status != "draft":
        raise HTTPException(status_code=409, detail={"error": "This suggestion was already decided.", "code": "already_decided"})
    s.status = "dismissed"
    s.decided_by = ctx.user_id
    s.decided_at = datetime.now(timezone.utc)
    await db.commit()
    return _sugg_out(s)
