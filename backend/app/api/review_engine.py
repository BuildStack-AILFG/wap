"""Review engine routes (Phase 3B). Every route needs the `review_engine` feature (402 otherwise) and a manager.

The review request play runs through the same framework as the revenue plays (standing authorization, first-batch review,
caps, quiet hours). The play, approvals and pause/revoke are the revenue routes' own handlers, called here with the play key
fixed to `review_request`, so a Pro or Premium workspace never needs the revenue_autopilot feature for them.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api import revenue_autopilot as revenue
from app.api.deps import Ctx, get_db, require_manager
from app.models.ai_action import AiPendingAction
from app.models.autopilot import AutopilotPlay
from app.models.template import WhatsAppTemplate
from app.services import entitlements, review_engine
from app.services.revenue_autopilot import engine
from app.services.revenue_autopilot import plays as P

PLAY = "review_request"
router = APIRouter(prefix="/review-engine", tags=["review-engine"], dependencies=[Depends(entitlements.require_feature(review_engine.FEATURE))])


class ReviewSettingsPatch(BaseModel):
    google_review_url: str = Field(default="", max_length=500)


async def _tenant(db, ctx: Ctx):
    return await revenue._tenant(db, ctx)


async def _template_summary(db, tenant, play) -> dict | None:
    """The template the play uses, or else the review template drafted here. Status tells the owner whether it can run yet."""
    if play is not None and play.template_id is not None:
        row, source = await db.get(WhatsAppTemplate, play.template_id), "selected"
    else:
        draft = ((tenant.settings or {}).get(review_engine.SETTING) or {}).get(review_engine.DRAFT_KEY)
        row, source = (await db.get(WhatsAppTemplate, uuid.UUID(draft)) if draft else None), "draft"
    if row is None:
        return None
    return {"id": str(row.id), "name": row.name, "status": row.status, "source": source,
            "rejection_reason": row.meta_rejection_reason}


@router.post("/template/draft")
async def create_template_draft(ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    """A DRAFT review template with the link variable and the "Tell us privately" quick reply. Never submitted or sent from here."""
    tenant = await _tenant(db, ctx)
    row = await review_engine.draft_template(db, tenant)
    await db.commit()
    return {"id": str(row.id), "name": row.name, "status": row.status}


@router.get("/overview")
async def overview(ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    now = engine.utcnow()
    play = await engine.play_row(db, tenant.id, PLAY)
    problem = await engine.static_problem(db, tenant, play) if play else "not_set_up"
    if play and play.status == "active" and problem is None:
        problem = await engine.authorization_problem(db, tenant, play)
    review = await engine.open_review(db, tenant, PLAY)
    link = review_engine.review_url(tenant)
    return {
        "title": P.PLAYS[PLAY].title,
        "description": P.PLAYS[PLAY].description,
        "category": P.PLAYS[PLAY].category,
        "frequency": engine._freq_text(PLAY),
        "status": engine.status_label(play, problem),
        "problem": problem,
        "problem_text": engine.PROBLEM_TEXT.get(problem) if problem else None,
        "template_id": str(play.template_id) if play and play.template_id else None,
        "template": await _template_summary(db, tenant, play),
        "first_batch_status": play.first_batch_status if play else "none",
        "pending_review_id": str(review.id) if review else None,
        "review_link": link or None,
        "review_link_valid": review_engine.valid_review_url(link),
        "stats": await review_engine.stats(db, tenant, now),
    }


@router.put("/settings")
async def save_settings(body: ReviewSettingsPatch, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    url = body.google_review_url.strip()
    if url and not review_engine.valid_review_url(url):
        raise HTTPException(status_code=400, detail={"error": "Enter your Google review link, starting with https:// (for example a g.page or Google Maps link)."})
    review_engine.set_review_url(tenant, url)
    await db.commit()
    return {"google_review_url": url or None, "valid": bool(url)}


@router.get("/stats")
async def stats(ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    return await review_engine.stats(db, tenant, engine.utcnow())


def _only_review(key: str) -> str:
    if key != PLAY:
        raise HTTPException(status_code=404, detail={"error": "That play does not exist here."})
    return key


@router.put("/plays/review_request")
async def update_play(body: revenue.PlayPatch, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    return await revenue.update_play(_only_review(PLAY), body=body, ctx=ctx, db=db)


@router.post("/plays/review_request/approve")
async def approve(ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    return await revenue.approve(_only_review(PLAY), ctx=ctx, db=db)


@router.post("/plays/review_request/pause")
async def pause(ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    return await revenue.pause(_only_review(PLAY), ctx=ctx, db=db)


@router.post("/plays/review_request/revoke")
async def revoke(ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    return await revenue.revoke(_only_review(PLAY), ctx=ctx, db=db)


async def _review_for_play(db, tenant, approval_id: uuid.UUID) -> None:
    row = await revenue._review(db, tenant, approval_id)
    if (row.args or {}).get("play_key") != PLAY:
        raise HTTPException(status_code=404, detail={"error": "That review does not exist here."})


@router.post("/reviews/{approval_id}/approve")
async def approve_review(approval_id: uuid.UUID, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    await _review_for_play(db, await _tenant(db, ctx), approval_id)
    return await revenue.approve_review(approval_id, ctx=ctx, db=db)


@router.post("/reviews/{approval_id}/reject")
async def reject_review(approval_id: uuid.UUID, ctx: Ctx = Depends(require_manager), db=Depends(get_db)) -> dict:
    await _review_for_play(db, await _tenant(db, ctx), approval_id)
    return await revenue.reject_review(approval_id, ctx=ctx, db=db)
