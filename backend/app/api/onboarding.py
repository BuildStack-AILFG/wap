"""Smart onboarding routes. Every route needs the `playbooks` feature (402 otherwise) and a manager (owner or admin)."""

from __future__ import annotations

import base64
import binascii
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import Ctx, get_db, require_manager
from app.models.onboarding import OnboardingItem, OnboardingRun
from app.models.tenant import Tenant
from app.services import entitlements
from app.services.ai import guards
from app.services.onboarding import FEATURE, MAX_AI_CALLS_PER_RUN, REVIEW_ALWAYS, OnboardingError, generate, golive
from app.services.playbooks import PLAYBOOKS, get as get_playbook
from app.services.tools.core import Actor

router = APIRouter(prefix="/onboarding", tags=["onboarding"], dependencies=[Depends(entitlements.require_feature(FEATURE))])


class UploadIn(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    content_base64: str = Field(min_length=1, max_length=400_000)


class RunIn(BaseModel):
    consent_chat_history: bool = False
    website_url: str | None = Field(None, max_length=300)
    answers: dict[str, str] = Field(default_factory=dict)
    industry: str | None = None
    upload: UploadIn | None = None


class IndustryIn(BaseModel):
    industry: str


class ItemPatch(BaseModel):
    payload: dict | None = None
    status: Literal["disabled", "ready"] | None = None


class ChangeIn(BaseModel):
    instruction: str = Field(min_length=3, max_length=600)


class GoLiveIn(BaseModel):
    scope: Literal["all", "agent_only"]


def _run_out(run: OnboardingRun, items: list[OnboardingItem] | None = None, cap: int = MAX_AI_CALLS_PER_RUN) -> dict:
    inputs = run.inputs or {}
    out = {"id": str(run.id), "status": run.status, "progress": run.progress, "industry": run.industry,
           "industry_suggested": run.industry_suggested, "industry_confirmed": bool(inputs.get("industry_confirmed")),
           "consent_chat_history": run.consent_chat_history, "consent_at": run.consent_at.isoformat() if run.consent_at else None,
           "ai_calls_used": run.ai_calls_used, "ai_calls_cap": cap, "warnings": inputs.get("warnings", []),
           "error": run.error, "last_golive": inputs.get("last_golive"), "created_at": run.created_at.isoformat()}
    if items is not None:
        out["items"] = [_item_out(i) for i in items]
        out["blocked_by_review"] = sum(1 for i in items if i.type in REVIEW_ALWAYS and i.status == "needs_review")
    return out


def _item_out(i: OnboardingItem) -> dict:
    return {"id": str(i.id), "type": i.type, "payload": i.payload, "status": i.status, "why": i.why, "version": i.version,
            "applied_ref": i.applied_ref, "proposed": (i.payload or {}).get("proposed")}


async def _run_for(db: AsyncSession, ctx: Ctx, run_id: uuid.UUID) -> OnboardingRun:
    run = await db.get(OnboardingRun, run_id)
    if run is None or run.tenant_id != ctx.tenant_id:
        raise HTTPException(status_code=404, detail={"error": "Setup not found."})
    return run


async def _item_for(db: AsyncSession, ctx: Ctx, item_id: uuid.UUID) -> OnboardingItem:
    item = await db.get(OnboardingItem, item_id)
    if item is None or item.tenant_id != ctx.tenant_id:
        raise HTTPException(status_code=404, detail={"error": "Item not found."})
    return item


def _err(exc: OnboardingError) -> HTTPException:
    return HTTPException(status_code=422, detail={"error": str(exc)})


@router.get("/current")
async def current(ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    run = (await db.execute(select(OnboardingRun).where(OnboardingRun.tenant_id == ctx.tenant_id)
                            .order_by(OnboardingRun.created_at.desc()).limit(1))).scalar_one_or_none()
    # The industry list is always returned: the owner needs it to confirm the industry while a run is in progress too.
    industries = [{"key": k, "title": v["title"]} for k, v in PLAYBOOKS.items()]
    tenant = await db.get(Tenant, ctx.tenant_id)
    # Phase 3C: a health workspace (clinic, or the owner's health_business setting) gets the health guards and the regulated-commerce block.
    health = await guards.is_health_workspace(db, tenant) if tenant is not None else False
    if run is None:
        return {"run": None, "industries": industries, "health_business": health}
    items = (await db.execute(select(OnboardingItem).where(OnboardingItem.run_id == run.id).order_by(OnboardingItem.type))).scalars().all()
    return {"run": _run_out(run, list(items), await generate.ai_call_cap(db)), "industries": industries, "health_business": health}




@router.post("/runs", status_code=201)
async def start(body: RunIn, ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    active = (await db.execute(select(OnboardingRun).where(OnboardingRun.tenant_id == ctx.tenant_id,
                                                           OnboardingRun.status.in_(("queued", "running"))))).scalars().first()
    if active is not None:
        raise HTTPException(status_code=409, detail={"error": "A setup is already running for this workspace."})
    tenant = await db.get(Tenant, ctx.tenant_id)
    upload = None
    if body.upload is not None:
        try:
            upload = (body.upload.filename, base64.b64decode(body.upload.content_base64, validate=True))
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=422, detail={"error": "The upload could not be read."}) from exc
    try:
        run = await generate.create_run(db, tenant, ctx.user_id, consent=body.consent_chat_history, website_url=body.website_url,
                                        answers=body.answers, upload=upload, industry=body.industry)
    except OnboardingError as exc:
        raise _err(exc)
    await db.commit()
    return _run_out(run, None, await generate.ai_call_cap(db))


@router.post("/runs/{run_id}/industry")
async def confirm_industry(run_id: uuid.UUID, body: IndustryIn, ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    run = await _run_for(db, ctx, run_id)
    tenant = await db.get(Tenant, ctx.tenant_id)
    try:
        await generate.set_industry(db, tenant, run, body.industry)
    except OnboardingError as exc:
        raise _err(exc)
    await db.commit()
    return {"ok": True, "industry": run.industry}


@router.post("/runs/{run_id}/retry")
async def retry(run_id: uuid.UUID, ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    run = await _run_for(db, ctx, run_id)
    generate.retry(run)
    await db.commit()
    return {"ok": True, "status": run.status}


@router.patch("/items/{item_id}")
async def edit_item(item_id: uuid.UUID, body: ItemPatch, ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    item = await _item_for(db, ctx, item_id)
    if body.payload is not None:
        item.payload = {**item.payload, **{k: v for k, v in body.payload.items() if k != "proposed"}, }
        item.status = "edited"
        item.version += 1
        flag_modified(item, "payload")
    elif body.status == "disabled":
        item.status = "disabled"
    elif body.status == "ready":
        item.status = "needs_review" if item.type in REVIEW_ALWAYS and not (item.payload.get("answer") or item.payload.get("text")) else "ready"
    item.updated_by = ctx.user_id
    await db.commit()
    return _item_out(item)


@router.post("/items/{item_id}/regenerate")
async def regenerate(item_id: uuid.UUID, ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    """Rebuild one item from the industry playbook (or blank it for the owner to write)."""
    item = await _item_for(db, ctx, item_id)
    run = await _run_for(db, ctx, item.run_id)
    pb = get_playbook(run.industry or "other")
    if item.type == "agent_settings":
        item.payload = {"tone": pb["default_tone"], "language": "English", "instructions": pb["goal"], "handoff_keywords": ["human", "agent", "call me"]}
    elif item.type in {"template", "automation", "segment"}:
        key = {"template": "templates", "automation": "automations", "segment": "segments"}[item.type]
        match = next((x for x in pb[key] if x["name"] == item.payload.get("name")), None)
        if match is not None:
            item.payload = dict(match)
    elif item.type == "faq":
        item.payload = {"topic": item.payload.get("topic"), "answer": ""}
    else:
        item.payload = {"text": ""}
    item.status = "needs_review" if item.type in REVIEW_ALWAYS or (item.type == "faq" and not item.payload.get("answer")) else "ready"
    item.version += 1
    item.why = "Rebuilt from the industry playbook."
    flag_modified(item, "payload")
    await db.commit()
    return _item_out(item)


@router.post("/items/{item_id}/change")
async def propose_change(item_id: uuid.UUID, body: ChangeIn, ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    """'Tell the AI what to change': the model proposes a new payload. It is shown highlighted and only applied when accepted."""
    item = await _item_for(db, ctx, item_id)
    run = await _run_for(db, ctx, item.run_id)
    tenant = await db.get(Tenant, ctx.tenant_id)
    base = {k: v for k, v in item.payload.items() if k != "proposed"}
    data = await generate._ai_json(db, tenant, run, "Edit this onboarding draft as the owner asks. Reply only with JSON of the changed "  # noqa: SLF001
                                   "fields, keeping the same keys.", f"Draft: {base}\nOwner asks: {body.instruction}")
    if not isinstance(data, dict) or not data:
        await db.commit()
        raise HTTPException(status_code=422, detail={"error": "The AI could not propose a change right now. Try again or edit it yourself."})
    item.payload = {**item.payload, "proposed": {k: v for k, v in data.items() if k in base}}
    flag_modified(item, "payload")
    await db.commit()
    return _item_out(item)


@router.post("/items/{item_id}/retry")
async def retry_faqs(item_id: uuid.UUID, ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    """Retry drafting the FAQ answers that the AI couldn't draft earlier. Uses the same per-run AI call cap."""
    item = await _item_for(db, ctx, item_id)
    if item.type != "faq_retry" or item.status == "disabled":
        raise HTTPException(status_code=409, detail={"error": "Nothing to retry here."})
    run = await _run_for(db, ctx, item.run_id)
    if run.ai_calls_used >= await generate.ai_call_cap(db):
        raise HTTPException(status_code=422, detail={"error": "This setup has used all its AI calls, so these FAQ answers can't be drafted. "
                                                              "Write them yourself under FAQs.", "code": "ai_cap"})
    tenant = await db.get(Tenant, ctx.tenant_id)
    from datetime import datetime, timezone
    result = await generate.retry_faq_drafts(db, tenant, run, item, datetime.now(timezone.utc))
    await db.commit()
    return {**_item_out(item), "retry": result}


@router.post("/items/{item_id}/accept")
async def accept(item_id: uuid.UUID, ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    item = await _item_for(db, ctx, item_id)
    proposed = (item.payload or {}).get("proposed")
    if not proposed:
        raise HTTPException(status_code=409, detail={"error": "Nothing to accept."})
    item.payload = {**{k: v for k, v in item.payload.items() if k != "proposed"}, **proposed}
    item.status = "edited"
    item.version += 1
    flag_modified(item, "payload")
    await db.commit()
    return _item_out(item)


@router.post("/items/{item_id}/discard")
async def discard(item_id: uuid.UUID, ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    item = await _item_for(db, ctx, item_id)
    item.payload = {k: v for k, v in item.payload.items() if k != "proposed"}
    flag_modified(item, "payload")
    await db.commit()
    return _item_out(item)


@router.post("/runs/{run_id}/go-live")
async def go_live(run_id: uuid.UUID, body: GoLiveIn, ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    run = await _run_for(db, ctx, run_id)
    tenant = await db.get(Tenant, ctx.tenant_id)
    try:
        summary = await golive.apply(db, tenant, Actor("user", ctx.user_id, ctx.role), run, body.scope)
    except OnboardingError as exc:
        raise _err(exc)
    return {"ok": True, **summary}
