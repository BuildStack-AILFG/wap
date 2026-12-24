"""Revenue autopilot routes (Phase 3A). Every route needs the `revenue_autopilot` feature (402 otherwise) and a manager.

Nothing here sends a message directly. Approving a play creates its standing authorization and the first-batch review; the
sends themselves happen in the scheduler through the tools executor (run_play).
"""

from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import Ctx, get_db, require_manager
from app.models.ai_action import AiPendingAction
from app.models.autopilot import AutopilotPlay
from app.models.tenant import Tenant
from app.models.template import WhatsAppTemplate
from app.services import entitlements
from app.services.revenue_autopilot import FEATURE, engine
from app.services.revenue_autopilot import plays as P
from app.services.tools import core as tools

router = APIRouter(prefix="/revenue-autopilot", tags=["revenue-autopilot"], dependencies=[Depends(entitlements.require_feature(FEATURE))])

GOALS = {
    "payment_recovery": "A polite reminder that a payment link is still open. Use the customer's first name, the amount and the payment link. No discounts.",
    "lead_followup": "A short, friendly follow-up to a lead who has not replied for a few days. Ask if they still need help. Use the first name.",
    "win_back": "A warm invitation to a past customer who has not been in touch for a while. Use the first name and the offer.",
    "renewal_reminder": "A reminder that a renewal date is coming up. Use the first name and the renewal date.",
}

# Whitelisted play settings and their ranges. Anything else is refused.
SETTING_RULES: dict[str, dict[str, tuple[int, int]]] = {
    "payment_recovery": {"after_hours": (1, 720)},
    "lead_followup": {"quiet_hours": (1, 720), "deal_idle_days": (1, 365)},
    "win_back": {"lapsed_days": (7, 730)},
    "renewal_reminder": {"cycle_days": (0, 730), "within_days": (0, 30)},
}
TEXT_SETTINGS = {"win_back": {"offer_text": 120}, "renewal_reminder": {"date_field": 60}}


class PlayPatch(BaseModel):
    enabled: bool | None = None
    template_id: uuid.UUID | None = None
    settings: dict | None = None


class PausePatch(BaseModel):
    paused: bool
    reason: str | None = Field(None, max_length=60)


class SettingsPatch(BaseModel):
    daily_caps: dict[str, int] | None = None
    monthly_budget_paise: int | None = None
    quiet_hours: dict[str, int] | None = None
    contact_gap_hours: int | None = None


def _err(exc: engine.EngineError) -> HTTPException:
    return HTTPException(status_code=400, detail={"error": exc.message, "code": exc.code})


async def _tenant(db, ctx: Ctx) -> Tenant:
    return await db.get(Tenant, ctx.tenant_id)


def _play_key(key: str) -> str:
    if key not in P.PLAYS:
        raise HTTPException(status_code=404, detail={"error": "That play does not exist."})
    return key


@router.get("/overview")
async def overview(ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    return await engine.overview(db, tenant, engine.utcnow())


@router.get("/plays/{key}/preview")
async def preview(key: str, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    key = _play_key(key)
    tenant = await _tenant(db, ctx)
    play = await engine.play_row(db, tenant.id, key)
    prev = await engine.preview(db, tenant, key, play, engine.utcnow())
    p = prev["plan"]
    c = engine.cfg(tenant)
    return {"key": key, "eligible": p["eligible"], "candidates": p["candidates"], "skipped": p["skipped"], "first": prev["first"],
            "daily_cap": c["daily_caps"][key], "effective_daily_cap": p["caps"][key], "quiet_hours": c["quiet_hours"],
            "monthly_budget_paise": c["monthly_budget_paise"], "contact_gap_hours": c["contact_gap_hours"],
            "spent_month_paise": p["spent_month"], "template_problem": p["template_problem"]}


@router.put("/plays/{key}")
async def update_play(key: str, body: PlayPatch, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    key = _play_key(key)
    tenant = await _tenant(db, ctx)
    play = await engine.ensure_play(db, tenant, key)
    spec = P.PLAYS[key]
    if body.enabled is not None:
        play.enabled = body.enabled
    if body.template_id is not None:
        tpl = await db.get(WhatsAppTemplate, body.template_id)
        if tpl is None or tpl.tenant_id != tenant.id or tpl.is_deleted:
            raise HTTPException(status_code=400, detail={"error": "That template does not exist in this workspace.", "code": "template_missing"})
        if tpl.category != spec.category:
            raise HTTPException(status_code=400, detail={"error": f"This play needs a {spec.category} template.", "code": "template_category"})
        play.template_id = tpl.id
    if body.settings is not None:
        merged = dict(play.settings or {})
        for name, value in body.settings.items():
            if name in SETTING_RULES.get(key, {}):
                lo, hi = SETTING_RULES[key][name]
                if not isinstance(value, int) or not lo <= value <= hi:
                    raise HTTPException(status_code=400, detail={"error": f"{name} must be a whole number from {lo} to {hi}.", "code": "invalid_input"})
            elif name in TEXT_SETTINGS.get(key, {}):
                if not isinstance(value, str) or len(value) > TEXT_SETTINGS[key][name]:
                    raise HTTPException(status_code=400, detail={"error": f"{name} is too long.", "code": "invalid_input"})
                if name == "date_field" and value and not re.fullmatch(r"[a-z0-9_]+", value):
                    raise HTTPException(status_code=400, detail={"error": "The date field must use lowercase letters, numbers and underscores.", "code": "invalid_input"})
            else:
                raise HTTPException(status_code=400, detail={"error": f"'{name}' is not a setting of this play.", "code": "invalid_input"})
            merged[name] = value
        play.settings = merged
    await db.flush()
    await engine.mark_stale(db, tenant, play)
    await db.commit()
    return {"ok": True}


@router.post("/plays/{key}/approve")
async def approve(key: str, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    key = _play_key(key)
    tenant = await _tenant(db, ctx)
    try:
        return await engine.approve_play(db, tenant, ctx.user_id, key, engine.utcnow())
    except engine.EngineError as exc:
        await db.rollback()
        raise _err(exc)


@router.post("/plays/{key}/pause")
async def pause(key: str, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    key = _play_key(key)
    await engine.pause_play(db, await _tenant(db, ctx), key)
    return {"ok": True}


@router.post("/plays/{key}/revoke")
async def revoke(key: str, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    key = _play_key(key)
    await engine.revoke_play(db, await _tenant(db, ctx), key, engine.utcnow())
    return {"ok": True}


@router.post("/plays/{key}/draft-template")
async def draft_template(key: str, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    """Missing play template: ask the template autopilot for a DRAFT. Nothing is submitted to Meta here."""
    key = _play_key(key)
    tenant = await _tenant(db, ctx)
    spec = P.PLAYS[key]
    res = await tools.execute(db, tenant, tools.Actor("user", ctx.user_id, ctx.role), "draft_template",
                              {"goal": GOALS[key], "language": "hinglish", "category_hint": spec.category})
    return {"ok": res.ok, "status": res.status, "message": res.message, "error_code": res.error_code, "data": res.data}


@router.post("/pause-all")
async def pause_all(body: PausePatch, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    try:
        c = await engine.save_cfg(db, tenant, {"paused_all": body.paused, "paused_reason": body.reason or "owner"})
    except engine.EngineError as exc:
        raise _err(exc)
    return {"paused_all": c["paused_all"], "paused_reason": c["paused_reason"]}


@router.put("/settings")
async def settings(body: SettingsPatch, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    patch = body.model_dump(exclude_none=True)
    try:
        c = await engine.save_cfg(db, tenant, patch)
    except engine.EngineError as exc:
        raise _err(exc)
    for play in (await db.execute(select(AutopilotPlay).where(AutopilotPlay.tenant_id == tenant.id))).scalars().all():
        await engine.mark_stale(db, tenant, play)
    await db.commit()
    return {"daily_caps": c["daily_caps"], "monthly_budget_paise": c["monthly_budget_paise"], "quiet_hours": c["quiet_hours"],
            "contact_gap_hours": c["contact_gap_hours"]}


@router.post("/reviews/{approval_id}/approve")
async def approve_review(approval_id: uuid.UUID, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    row = await _review(db, tenant, approval_id)
    _refuse_while_paused(tenant)
    res = await tools.approve(db, tenant, approval_id, tools.Actor("user", ctx.user_id, ctx.role))
    if not res.ok:
        raise HTTPException(status_code=409, detail={"error": res.message, "code": res.error_code})
    return {"ok": True, "play_key": row.args.get("play_key"), "message": res.message, "data": res.data}


@router.post("/reviews/{approval_id}/reject")
async def reject_review(approval_id: uuid.UUID, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    row = await _review(db, tenant, approval_id)
    _refuse_while_paused(tenant)
    key = row.args.get("play_key")
    res = await tools.reject(db, tenant, approval_id, tools.Actor("user", ctx.user_id, ctx.role))
    if not res.ok:
        raise HTTPException(status_code=409, detail={"error": res.message, "code": res.error_code})
    await engine.on_review_rejected(db, tenant, key)  # rejecting the first batch pauses the play
    return {"ok": True, "play_key": key, "paused": True}


PAUSED_REVIEW_TEXT = "Autopilot is paused, so this review stays pending. It shows again here when autopilot is on."


def _refuse_while_paused(tenant: Tenant) -> None:
    """A review decided while Pause all is on stays pending: nothing is run, rejected or failed, and it shows again on unpause."""
    if engine.cfg(tenant)["paused_all"]:
        raise HTTPException(status_code=409, detail={"error": PAUSED_REVIEW_TEXT, "code": "autopilot_paused"})


async def _review(db, tenant: Tenant, approval_id: uuid.UUID) -> AiPendingAction:
    row = (await db.execute(select(AiPendingAction).where(AiPendingAction.id == approval_id, AiPendingAction.tenant_id == tenant.id,
                                                          AiPendingAction.tool.in_(("run_play", "run_review_request"))))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "That review does not exist."})
    return row
