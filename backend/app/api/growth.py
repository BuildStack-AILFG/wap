"""Phase 1 Pro features: the ROI report and the owner daily briefing settings. Every route is gated by its feature key (never by plan id)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import Ctx, get_db, require_manager
from app.models.tenant import Tenant
from app.services import briefing, roi, team_hub
from app.services.entitlements import require_feature

router = APIRouter(tags=["growth"])


async def _tenant(db: AsyncSession, ctx: Ctx) -> Tenant:
    t = await db.get(Tenant, ctx.tenant_id)
    if t is None:
        raise HTTPException(status_code=404, detail={"error": "Workspace not found."})
    return t


# ---- ROI ------------------------------------------------------------------------------------------------------------------

@router.get("/analytics/roi")
async def roi_report(from_: date | None = Query(None, alias="from"), to: date | None = None,
                     ctx: Ctx = Depends(require_feature("roi_dashboard")), db: AsyncSession = Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    default_from, default_to = roi.window_for(tenant, datetime.now(timezone.utc))
    start, end = from_ or default_from, to or default_to
    if end < start:
        raise HTTPException(status_code=422, detail={"error": "The end date is before the start date."})
    if (end - start).days >= roi.MAX_RANGE_DAYS:
        raise HTTPException(status_code=422, detail={"error": f"Choose a range of {roi.MAX_RANGE_DAYS} days or less."})
    report = await roi.summary(db, tenant, start, end)
    s, e = roi.range_bounds(team_hub.tenant_tz(tenant), start, end)
    report["broadcast_results"] = await roi.broadcast_results(db, ctx.tenant_id, s, e)
    report["estimates"] = ["hours_saved_estimate"]
    return report


class RoiSettingsIn(BaseModel):
    minutes_per_reply: float = Field(ge=roi.MIN_MINUTES_PER_REPLY, le=roi.MAX_MINUTES_PER_REPLY)


@router.get("/analytics/roi/settings")
async def get_roi_settings(ctx: Ctx = Depends(require_feature("roi_dashboard")), db: AsyncSession = Depends(get_db)) -> dict:
    return {"minutes_per_reply": roi.minutes_per_reply(await _tenant(db, ctx))}


@router.put("/analytics/roi/settings", dependencies=[Depends(require_feature("roi_dashboard"))])
async def put_roi_settings(body: RoiSettingsIn, ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    tenant.settings = {**(tenant.settings or {}), "roi": {**((tenant.settings or {}).get("roi") or {}), "minutes_per_reply": body.minutes_per_reply}}
    flag_modified(tenant, "settings")
    await db.commit()
    return {"minutes_per_reply": roi.minutes_per_reply(tenant)}


# ---- owner daily briefing ----------------------------------------------------------------------------------------------------

class BriefingSettingsIn(BaseModel):
    enabled: bool
    send_hour: int = Field(default=briefing.DEFAULT_SEND_HOUR, ge=0, le=23)
    owner_phone: str | None = Field(default=None, max_length=32)
    owner_name: str | None = Field(default=None, max_length=60)
    owner_opt_in: bool = False


@router.get("/briefing/settings", dependencies=[Depends(require_feature("owner_briefing"))])
async def get_briefing_settings(ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    return briefing.config_view(await _tenant(db, ctx))


@router.put("/briefing/settings", dependencies=[Depends(require_feature("owner_briefing"))])
async def put_briefing_settings(body: BriefingSettingsIn, ctx: Ctx = Depends(require_manager), db: AsyncSession = Depends(get_db)) -> dict:
    tenant = await _tenant(db, ctx)
    try:
        return await briefing.save_settings(db, tenant, enabled=body.enabled, send_hour=body.send_hour, owner_phone=body.owner_phone,
                                            owner_name=body.owner_name, owner_opt_in=body.owner_opt_in, now=datetime.now(timezone.utc))
    except briefing.BriefingError as exc:
        raise HTTPException(status_code=exc.status, detail={"error": exc.message})
