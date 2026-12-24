"""The `run_play` tool (Phase 3A). Registered with the executor; loaded from app/services/tools/builtin.py.

- Costly: it sends to customers, so it never runs directly. It runs without a per-send approval only when `auto_check` says
  the play's standing authorization holds (active, approved template, rules unchanged, first batch approved, nothing paused).
  Otherwise the executor creates a normal pending approval (the 2A behaviour).
- `first_batch: true` is the first-batch review. Approving it sends nothing; it only marks the first batch as approved.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant import Tenant
from app.services import review_engine
from app.services.revenue_autopilot import FEATURE, engine
from app.services.revenue_autopilot import plays as P
from app.services.tools.core import ToolError, ToolSpec, register


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunPlayArgs(_Strict):
    play_key: Literal["payment_recovery", "lead_followup", "win_back", "renewal_reminder"]
    first_batch: bool = False
    eligible: int = Field(0, ge=0)
    preview: list[dict] = Field(default_factory=list, max_length=5)


async def _run(db: AsyncSession, tenant: Tenant, a: RunPlayArgs) -> dict:
    now = engine.utcnow()
    play = await engine.play_row(db, tenant.id, a.play_key)
    if a.first_batch:
        if play is None:
            raise ToolError("not_set_up", "This play is not set up.")
        if play.first_batch_status == "approved":
            return {"first_batch": "already_approved", "sent": 0}
        if play.first_batch_status != "pending":
            raise ToolError("first_batch_not_pending", "There is no first-batch review waiting for this play.")
        if play.status != "active":
            raise ToolError("not_active", "This play is not active any more.")
        problem = await engine.static_problem(db, tenant, play)
        if problem:
            raise ToolError(problem, engine.PROBLEM_TEXT.get(problem, "This play is blocked."))
        play.first_batch_status = "approved"
        await db.flush()
        return {"first_batch": "approved", "sent": 0, "play_key": a.play_key, "authorization_id": str(play.id)}
    if play is None or play.status != "active":
        raise ToolError("not_active", "This play is not active. Approve it first.")
    problem = await engine.authorization_problem(db, tenant, play)
    if problem:
        raise ToolError(problem, engine.PROBLEM_TEXT.get(problem, "This play is blocked."))
    result = await engine.run_batch(db, tenant, play, now)
    return {"play_key": a.play_key, "authorization_id": str(play.id), **result}


async def _auto_check(db: AsyncSession, tenant: Tenant, a: RunPlayArgs) -> bool:
    if a.first_batch:
        return False
    play = await engine.play_row(db, tenant.id, a.play_key)
    return await engine.authorization_problem(db, tenant, play) is None


async def _describe(db: AsyncSession, tenant: Tenant, a: RunPlayArgs) -> tuple[str, str | None]:
    title = P.PLAYS[a.play_key].title
    if a.first_batch:
        return (f"First-batch review for {title}: showing {len(a.preview)} of {a.eligible} recipients. "
                "Nothing is sent until you approve. Approving lets this play run within its approved rules.", None)
    play = await engine.play_row(db, tenant.id, a.play_key)
    p = await engine.plan(db, tenant, a.play_key, play, engine.utcnow(), use_caps=True)
    return (f"Run {title} now: {p['eligible']} eligible, {sum(p['skipped'].values())} skipped. Each message is checked again when it goes out.",
            f"About {p['eligible']} WhatsApp messages, billed by Meta")


class RunReviewArgs(RunPlayArgs):
    """Phase 3B: the review request play has its own tool, so it is gated by review_engine and not by revenue_autopilot."""
    play_key: Literal["review_request"]


register(ToolSpec(
    "run_review_request", "Run the review request play now. Asks eligible customers for a Google review with your review link, within its caps and quiet hours.",
    "costly", RunReviewArgs, _run, feature=review_engine.FEATURE, min_role="admin", describe=_describe, auto_check=_auto_check, commits_inside=True,
))


register(ToolSpec(
    "run_play", "Run a revenue autopilot play now. Sends only to eligible customers, within its caps, budget and quiet hours.",
    "costly", RunPlayArgs, _run, feature=FEATURE, min_role="admin", describe=_describe, auto_check=_auto_check, commits_inside=True,
))
