"""Go-live: applies the owner's approved items through the tools executor, so every change is audited and checked for
role, feature and quota. Each applied item records the id of what it created; a second run skips applied items, so nothing
is duplicated. Anything that sends to customers waits for approval and is never sent here.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.models.onboarding import OnboardingItem, OnboardingRun
from app.models.template import WhatsAppTemplate
from app.models.tenant import Tenant
from app.services import quotas, template_autopilot
from app.services.onboarding import REVIEW_ALWAYS, OnboardingError
from app.services.playbooks import resolve_rules
from app.services.tools.core import Actor, execute

SCOPES = ("all", "agent_only")
ORDER = ("agent_settings", "faq", "price", "policy", "segment", "automation", "template", "first_campaign")
KNOWLEDGE = ("faq", "price", "policy")
QUOTA_CODES = {"quota", "quota_exceeded", "max_knowledge_sources", "max_automation_flows"}
NO_CONTACTS = "no contacts who can receive messages"  # the broadcast audience check's message; a campaign waits on it, never fails


def _blockers(items: list[OnboardingItem]) -> list[OnboardingItem]:
    return [i for i in items if i.type in REVIEW_ALWAYS and i.status == "needs_review"]


async def _mark(db: AsyncSession, item: OnboardingItem, status: str, applied_ref: dict | None, now: datetime) -> None:
    item.status = status
    item.applied_ref = applied_ref if applied_ref is not None else item.applied_ref
    item.updated_at = now
    await db.commit()


async def apply(db: AsyncSession, tenant: Tenant, actor: Actor, run: OnboardingRun, scope: str,
                now: datetime | None = None) -> dict:
    """Apply the run. Returns a summary: applied, skipped, waiting, failed, pending_approvals."""
    if scope not in SCOPES:
        raise OnboardingError("Choose 'Turn on AI agent only' or 'Apply everything'.")
    if run.status != "ready":
        raise OnboardingError("Setup isn't finished yet. Wait for the review step.")
    if not (run.inputs or {}).get("industry_confirmed"):
        raise OnboardingError("Confirm your industry first.")
    now = now or datetime.now(timezone.utc)
    items = (await db.execute(select(OnboardingItem).where(OnboardingItem.run_id == run.id))).scalars().all()
    if scope == "all":
        blocked = _blockers(items)
        if blocked:
            raise OnboardingError(f"Review {len(blocked)} price or policy item(s) before you apply everything.")
    wanted = {"agent_settings"} if scope == "agent_only" else set(ORDER)
    todo = sorted((i for i in items if i.type in wanted and i.status not in {"applied", "disabled", "wont_fit", "needs_review"}),
                  key=lambda i: ORDER.index(i.type))
    summary: dict = {"applied": [], "skipped": [], "waiting": [], "failed": [], "pending_approvals": [], "faqs_left_for_review": 0}
    if scope == "all":  # FAQs still under review stay as drafts; they are counted, not applied
        summary["faqs_left_for_review"] = sum(1 for i in items if i.type == "faq" and i.status == "needs_review")
    # Template limit known to the code (plan quota "max_templates"). Templates over the room left are "won't fit".
    from sqlalchemy import func as _func
    from app.models.template import WhatsAppTemplate as _T
    existing_templates = (await db.execute(select(_func.count()).select_from(_T).where(_T.tenant_id == tenant.id, _T.is_deleted.is_(False)))).scalar_one()
    template_room = quotas.template_room_left(await quotas.quotas_for(db, tenant.id), existing_templates)
    segment_ids = {i.payload.get("name"): (i.applied_ref or {}).get("segment_id") for i in items if i.type == "segment" and i.applied_ref}

    for item in todo:
        label = item.payload.get("name") or item.payload.get("topic") or item.type
        if item.type == "agent_settings":
            p = item.payload
            res = await execute(db, tenant, actor, "update_ai_agent_settings", {
                "tone": p.get("tone"), "language": p.get("language"), "instructions": p.get("instructions"),
                "handoff_keywords": p.get("handoff_keywords")})
            await _outcome(db, item, res, {"ai_settings": True}, now, summary, label)
        elif item.type in KNOWLEDGE:
            content = (item.payload.get("answer") or item.payload.get("text") or "").strip()
            if not content:
                summary["skipped"].append(f"{label}: no answer written yet")
                continue
            title = (item.payload.get("topic") or item.type).replace("_", " ").capitalize()[:120]
            res = await execute(db, tenant, actor, "add_knowledge_text", {"title": title, "content": content[:20000]})
            await _outcome(db, item, res, {"source_id": (res.data or {}).get("source_id")}, now, summary, label)
        elif item.type == "segment":
            res = await execute(db, tenant, actor, "create_segment", {
                "name": item.payload["name"], "match": item.payload.get("match", "all"),
                "rules": resolve_rules(item.payload.get("rules", []), now.date())})
            await _outcome(db, item, res, {"segment_id": (res.data or {}).get("segment_id")}, now, summary, label)
        elif item.type == "automation":
            res = await execute(db, tenant, actor, "create_automation_draft", {
                "name": item.payload["name"], "texts": item.payload.get("texts", []), "trigger": item.payload.get("trigger", "incoming_message")})
            await _outcome(db, item, res, {"flow_id": (res.data or {}).get("flow_id")}, now, summary, label)
        elif item.type == "template":
            if template_room is not None and (item.applied_ref or {}).get("template_id") is None:
                if template_room <= 0:
                    await _mark(db, item, "wont_fit", None, now)
                    item.why = "Won't fit your plan: template limit reached."
                    await db.commit()
                    summary["skipped"].append(f"{label}: won't fit your plan")
                    continue
                template_room -= 1
            await _template(db, tenant, actor, item, now, summary, label)
        elif item.type == "first_campaign":
            await _campaign(db, tenant, actor, item, now, summary, label, segment_ids)
    # Recorded for every scope, so the dashboard card knows the owner has turned something on.
    run.inputs = {**(run.inputs or {}), "last_golive": {"at": now.isoformat(), "scope": scope, "applied": len(summary["applied"])}}
    flag_modified(run, "inputs")
    await db.commit()
    return summary


async def _outcome(db, item, res, applied_ref, now, summary, label) -> None:
    if res.ok:
        await _mark(db, item, "applied", applied_ref, now)
        summary["applied"].append(label)
    elif res.error_code in QUOTA_CODES:
        await _mark(db, item, "wont_fit", None, now)
        item.why = "Won't fit your plan: a plan limit was reached."
        await db.commit()
        summary["skipped"].append(f"{label}: won't fit your plan")
    else:
        summary["failed"].append(f"{label}: {res.message or res.error_code}")


async def _template(db, tenant, actor, item, now, summary, label) -> None:
    res = await execute(db, tenant, actor, "create_template_draft", {
        "name": item.payload["name"], "category": item.payload["category"], "body": item.payload["body"],
        "body_examples": item.payload.get("body_examples", []), "footer": item.payload.get("footer")})
    if not res.ok:
        if res.error_code in QUOTA_CODES:
            await _mark(db, item, "wont_fit", None, now)
            summary["skipped"].append(f"{label}: won't fit your plan")
        else:
            summary["failed"].append(f"{label}: {res.message or res.error_code}")
        return
    tid = (res.data or {}).get("template_id")
    tpl = await db.get(WhatsAppTemplate, uuid.UUID(tid)) if tid else None
    if tpl is not None and tpl.status == "approved":
        await _mark(db, item, "applied", {"template_id": tid, "submitted": True}, now)
        summary["applied"].append(label)
        return
    # Submitting counts toward the autopilot's daily cap. If the cap is reached, the draft stays and the owner is told.
    ta = dict((tenant.settings or {}).get("template_autopilot") or {})
    today = now.date().isoformat()
    if ta.get("day") != today:
        ta["day"], ta["today"] = today, 0
    if ta.get("today", 0) >= template_autopilot.MAX_PER_TENANT_PER_DAY:
        summary["waiting"].append(f"{label}: daily template limit reached, submit it tomorrow")
        await _mark(db, item, "ready", {"template_id": tid, "submitted": False}, now)
        return
    sub = await execute(db, tenant, actor, "submit_template", {"template_id": tid})
    ta["today"] = ta.get("today", 0) + 1
    tenant.settings = {**(tenant.settings or {}), "template_autopilot": ta}
    flag_modified(tenant, "settings")
    await db.commit()
    if sub.ok:
        await _mark(db, item, "applied", {"template_id": tid, "submitted": True}, now)
        summary["applied"].append(label)
    else:
        await _mark(db, item, "ready", {"template_id": tid, "submitted": False}, now)
        summary["failed"].append(f"{label}: {sub.message or sub.error_code}")


async def on_template_approved(db: AsyncSession, tenant_id: uuid.UUID, template_id: uuid.UUID) -> int:
    """Called by the template status webhook on APPROVED (O2). A campaign that was waiting for this template gets its draft and ONE
    pending send approval on the AI actions page. Never sends by itself. Idempotent: a campaign that already has a broadcast is skipped."""
    tpl = await db.get(WhatsAppTemplate, template_id)
    tenant = await db.get(Tenant, tenant_id)
    if tpl is None or tenant is None or tpl.status != "approved":
        return 0
    waiting = (await db.execute(select(OnboardingItem).where(
        OnboardingItem.tenant_id == tenant_id, OnboardingItem.type == "first_campaign", OnboardingItem.status == "waiting"))).scalars().all()
    actor = Actor(type="system", user_id=None, role="owner")
    created = 0
    for item in waiting:
        if item.payload.get("template") != tpl.name:
            continue
        run_items = (await db.execute(select(OnboardingItem).where(OnboardingItem.run_id == item.run_id))).scalars().all()
        segment_ids = {i.payload.get("name"): (i.applied_ref or {}).get("segment_id") for i in run_items if i.type == "segment" and i.applied_ref}
        summary: dict = {"applied": [], "skipped": [], "waiting": [], "failed": [], "pending_approvals": []}
        await _campaign(db, tenant, actor, item, datetime.now(timezone.utc), summary, item.payload.get("name") or "campaign", segment_ids)
        created += len(summary["pending_approvals"])
    return created


async def _campaign(db, tenant, actor, item, now, summary, label, segment_ids) -> None:
    if (item.applied_ref or {}).get("broadcast_id"):
        summary["skipped"].append(f"{label}: already created")
        return
    tpl = (await db.execute(select(WhatsAppTemplate).where(WhatsAppTemplate.tenant_id == tenant.id, WhatsAppTemplate.name == item.payload["template"],
                                                           WhatsAppTemplate.is_deleted.is_(False)))).scalars().first()
    if tpl is None or tpl.status != "approved":
        summary["waiting"].append(f"{label}: waits until its template is approved by Meta")
        await _mark(db, item, "waiting", {"waiting_for": item.payload["template"]}, now)  # on_template_approved picks it up
        return
    seg = segment_ids.get(item.payload.get("segment"))
    draft = await execute(db, tenant, actor, "create_broadcast_draft", {
        "name": item.payload["name"], "template_id": str(tpl.id),
        "audience_type": "segment" if seg else "all_contacts", "segment_id": seg,
        "variable_mapping": item.payload.get("variable_mapping", {})})
    if not draft.ok:
        if draft.error_code == "invalid_audience" and NO_CONTACTS in (draft.message or ""):
            # Nobody to send to yet: the campaign waits for contacts (a re-run of go-live tries again). Nothing is sent.
            await _mark(db, item, "waiting", {"waiting_kind": "contacts", "segment_id": seg, "segment": item.payload.get("segment")}, now)
            summary["waiting"].append(f"{label}: waits for contacts in its audience")
            return
        summary["failed"].append(f"{label}: {draft.message or draft.error_code}")
        return
    bid = (draft.data or {}).get("broadcast_id")
    # Sending is costly: the executor always makes it a pending approval, never a send.
    sent = await execute(db, tenant, actor, "send_broadcast", {"broadcast_id": bid})
    await _mark(db, item, "applied", {"broadcast_id": bid, "approval_id": str(sent.approval_id) if sent.approval_id else None}, now)
    summary["pending_approvals"].append(label)
