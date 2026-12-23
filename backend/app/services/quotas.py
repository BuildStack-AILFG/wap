"""Plan quota lookup and enforcement. A missing/negative quota means unlimited."""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from sqlalchemy import func, select

from app.models.plan import Plan
from app.models.tenant import Tenant
from app.models.template import WhatsAppTemplate


async def quotas_for(db: AsyncSession, tenant_id: uuid.UUID) -> dict:
    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        return {}
    plan = await db.get(Plan, tenant.plan_id)
    return {**((plan.quotas if plan else None) or {}), **(tenant.quotas_override or {})}


async def enforce(db: AsyncSession, tenant_id: uuid.UUID, key: str, current: int, adding: int = 1, label: str | None = None) -> None:
    """Raise 402 if adding `adding` to `current` would exceed the plan's `key` quota."""
    limit = (await quotas_for(db, tenant_id)).get(key)
    if limit is None or limit < 0:
        return
    if current + adding > limit:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail={"error": f"Your plan allows {limit} {label or key.replace('max_', '').replace('_', ' ')}. Upgrade your plan to add more.", "quota": key},
        )


async def enforce_template_create(db: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Gate a NEW template (create, duplicate, AI-created). Existing templates above the limit are never deleted or blocked."""
    current = (await db.execute(select(func.count(WhatsAppTemplate.id)).where(WhatsAppTemplate.tenant_id == tenant_id,
                                                                              WhatsAppTemplate.is_deleted.is_(False)))).scalar_one()
    await enforce(db, tenant_id, "max_templates", current, label="templates")


def template_room_left(quotas: dict, current: int) -> int | None:
    """How many more templates the plan allows (None = unlimited). Used by onboarding's "won't fit" check."""
    limit = quotas.get("max_templates")
    if limit is None or limit < 0:
        return None
    return max(0, limit - current)

