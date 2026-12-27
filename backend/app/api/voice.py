"""Voice notes status (Phase 3B Part 1, banner): whether this workspace has used up its voice minutes for the month.

Every member of the workspace can read it (the banner shows to all). It only reports; nothing here changes usage.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import Ctx, get_ctx, get_db
from app.models.tenant import Tenant
from app.services import entitlements, quotas, voice

router = APIRouter(prefix="/voice", tags=["voice"])


@router.get("/status")
async def status(ctx: Ctx = Depends(get_ctx), db=Depends(get_db)) -> dict:
    tenant = await db.get(Tenant, ctx.tenant_id)
    if tenant is None:
        return {"enabled": False, "over_limit": False, "limit_minutes": 0, "used_minutes": 0.0}
    enabled = await entitlements.has_feature(db, tenant, voice.FEATURE)
    limit = (await quotas.quotas_for(db, tenant.id)).get(voice.QUOTA) or 0
    used = voice.seconds_used_this_month(tenant) / 60
    return {
        "enabled": enabled,
        "limit_minutes": limit,
        "used_minutes": round(used, 1),
        # Over the limit for a plan that has voice notes: customers are asked to type until next month.
        "over_limit": bool(enabled and limit > 0 and used >= limit),
    }
