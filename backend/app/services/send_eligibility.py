"""Who may receive an AI-era or approved send. Used by the tools executor only; the manual broadcast route is unchanged.

Rules, in order: an opted-out contact is never sent to. When `require_opt_in_for_ai_sends` is on, a contact must also have
`whatsapp_opt_in` set to true. The setting defaults to on for plans with `playbooks` or `template_autopilot`, and to off otherwise.
A recipient with no contact record has no opt-in, so it is skipped when the rule is on.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.broadcast import BroadcastRecipient
from app.models.contact import Contact
from app.models.tenant import Tenant
from app.services import entitlements

SETTING = "require_opt_in_for_ai_sends"


async def opt_in_required(db: AsyncSession, tenant: Tenant) -> bool:
    explicit = (tenant.settings or {}).get(SETTING)
    if explicit is not None:
        return bool(explicit)
    return (await entitlements.has_feature(db, tenant, "playbooks")) or (await entitlements.has_feature(db, tenant, "template_autopilot"))


async def classify(db: AsyncSession, tenant: Tenant, broadcast_id: uuid.UUID) -> dict:
    """Split the still-pending recipients of a broadcast. Read-only."""
    required = await opt_in_required(db, tenant)
    rows = (await db.execute(
        select(BroadcastRecipient.id, Contact.opted_out, Contact.whatsapp_opt_in)
        .outerjoin(Contact, Contact.id == BroadcastRecipient.contact_id)
        .where(BroadcastRecipient.broadcast_id == broadcast_id, BroadcastRecipient.status == "pending")
    )).all()
    eligible, opted_out, no_opt_in = [], [], []
    for rid, opted, opt_in in rows:
        if opted:
            opted_out.append(rid)
        elif required and opt_in is not True:
            no_opt_in.append(rid)
        else:
            eligible.append(rid)
    return {"required": required, "eligible": eligible, "opted_out": opted_out, "no_opt_in": no_opt_in}


def autopilot_block_reason(contact: Contact | None) -> str | None:
    """Phase 3A: revenue autopilot sends always need an explicit opt-in (no setting can switch this off). Returns the skip reason,
    or None when the contact may be messaged by autopilot."""
    if contact is None:
        return "no_contact"
    if contact.opted_out:
        return "opted_out"
    if contact.whatsapp_opt_in is not True:
        return "no_opt_in"
    return None


def describe(name: str, c: dict) -> str:
    skipped = len(c["opted_out"]) + len(c["no_opt_in"])
    return (f"Send campaign '{name}' now: {len(c['eligible'])} eligible, {skipped} skipped (no opt-in / opted out: "
            f"{len(c['no_opt_in'])} no opt-in, {len(c['opted_out'])} opted out).")
