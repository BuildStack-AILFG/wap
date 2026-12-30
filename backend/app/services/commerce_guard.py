"""Phase 3C regulated commerce: in a health workspace, prescription medicines are not sold on WhatsApp.

A product is restricted when the owner flags it (`products.restricted`) or its name, category or description matches the medicine
keywords below. A health workspace is the same test as the AI health guard (`app/services/ai/guards.py`). In a health workspace:
- a catalog message that would include a visible restricted product is refused (the catalog message cannot leave single products out);
- a checkout payment link for an order with a restricted item is refused, and the chat goes to a human.
Outside health workspaces nothing changes.
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.commerce import Product
from app.models.tenant import Tenant
from app.services.ai import guards

MEDICINE = re.compile(
    r"\b(medicine|medicines|medication|medications|tablet|tablets|capsule|capsules|syrup|drug|drugs|prescription|rx|injection|"
    r"ointment|antibiotic|paracetamol|ibuprofen)\b|दवा|दवाई|गोली|dawai|dawa|goli",
    re.IGNORECASE,
)

CATALOG_BLOCKED = {
    "en": "Your catalog includes prescription medicines, which can't be sent on WhatsApp in a health workspace. Hide them from the catalog first.",
    "hinglish": "Catalog mein prescription medicines hain, jo health workspace mein WhatsApp par nahi bheji ja sakti. Pehle unhe catalog se hide karein.",
}
ORDER_BLOCKED = {
    "en": "Sorry, prescription medicines can't be paid for online here. Our team will help you with this.",
    "hinglish": "Maaf kijiye, prescription medicines ka online payment yahan nahi ho sakta. Hamari team aapki madad karegi.",
}


def matches_medicine(*parts: str | None) -> bool:
    return bool(MEDICINE.search(" ".join(p for p in parts if p)))


def product_restricted(p: Product) -> bool:
    return bool(p.restricted) or matches_medicine(p.name, p.description, p.category)


def item_restricted(item: dict) -> bool:
    return bool(item.get("restricted")) or matches_medicine(item.get("name"), item.get("description"), item.get("category"))


async def catalog_blocked(db: AsyncSession, tenant: Tenant) -> list[Product]:
    """Visible restricted products that a catalog message would show. Empty unless this is a health workspace."""
    if not await guards.is_health_workspace(db, tenant):
        return []
    rows = (await db.execute(select(Product).where(Product.tenant_id == tenant.id, Product.is_visible.is_(True)))).scalars().all()
    return [p for p in rows if product_restricted(p)]


async def order_blocked(db: AsyncSession, tenant: Tenant, items: list[dict]) -> bool:
    if not await guards.is_health_workspace(db, tenant):
        return False
    return any(item_restricted(i) for i in items or [])


async def payment_text_blocked(db: AsyncSession, tenant: Tenant, description: str | None) -> bool:
    """A payment link whose description names a medicine can't be sent in a health workspace (flows and reminders see only the description)."""
    return matches_medicine(description) and await guards.is_health_workspace(db, tenant)


def language_for(text: str | None) -> str:
    return guards.language(text or "")
