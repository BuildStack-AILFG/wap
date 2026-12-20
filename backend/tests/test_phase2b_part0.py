"""Phase 2B Part 0: opt-in enforcement for AI/approval sends, and the seven new executor tools."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.broadcast import BroadcastRecipient
from app.models.contact import Contact
from app.models.tenant import Tenant
from app.services.tools.core import Actor, approve
from tests.conftest import approved_template, db_session
from tests.test_plans_admin import set_plan
from tests.test_phase2a import _run_as
from tests.test_templates_broadcasts import _contacts, _sync


async def _set_contact_flags(ws, flags: dict[str, dict]) -> None:
    """flags: phone -> {"opted_out": bool, "whatsapp_opt_in": bool|None}"""
    async with await db_session() as db:
        rows = (await db.execute(select(Contact).where(Contact.tenant_id == uuid.UUID(ws.tenant_id)))).scalars().all()
        for c in rows:
            for key, value in flags.get(c.phone, {}).items():
                setattr(c, key, value)
        await db.commit()


async def _draft_broadcast(ws, meta) -> str:
    await _sync(ws, meta, approved_template("promo_offer"))
    tpl = next(x for x in (await ws.get("/templates")).json() if x["name"] == "promo_offer")
    r = await ws.post("/broadcasts", json={"name": "Spring", "template_id": tpl["id"], "audience": {"type": "all_contacts"},
                                           "variable_mapping": {"body": {"1": {"source": "name"}, "2": {"source": "fixed", "value": "10%"}}}})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _set_setting(ws, value) -> None:
    async with await db_session() as db:
        t = await db.get(Tenant, uuid.UUID(ws.tenant_id))
        t.settings = {**(t.settings or {}), "require_opt_in_for_ai_sends": value}
        await db.commit()


PHONES = ["919800000001", "919800000002", "919800000003", "919800000004"]


async def _seed(ws, meta):
    await _contacts(ws, 4, prefix="91980000000")
    # phones are 919800000000..03 from the helper; map explicitly by reading them back
    return await _draft_broadcast(ws, meta)


async def _recipient_statuses(bid: str) -> dict[str, str]:
    async with await db_session() as db:
        rows = (await db.execute(select(BroadcastRecipient).where(BroadcastRecipient.broadcast_id == uuid.UUID(bid)))).scalars().all()
        return {r.phone: r.status for r in rows}


async def test_opted_out_contacts_are_skipped_on_the_executor_path(wsa, meta, frozen_clock):
    from app.services import broadcasts
    await set_plan(wsa, "growth")
    await _set_setting(wsa, False)
    bid = await _seed(wsa, meta)
    phones = sorted(await _recipient_statuses(bid))
    await _set_contact_flags(wsa, {phones[0]: {"opted_out": True}})
    r = await _run_as(wsa, "send_broadcast", {"broadcast_id": bid})
    assert r.status == "pending_approval"
    # opt-out is re-checked at approval time, because it can change while the send waits
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        done = await approve(db, tenant, r.approval_id, Actor("user", None, "owner"))
    assert done.ok and done.data["recipients"] == 3 and done.data["skipped"] == 1
    await broadcasts.drain()  # let the real worker finish, so no 'sending' campaign is left orphaned for a later test's scheduler
    statuses = await _recipient_statuses(bid)
    assert statuses[phones[0]] == "skipped"
    assert sorted(statuses[p] for p in phones[1:]) == ["sent", "sent", "sent"]  # the eligible three were sent, the opted-out one never was


async def test_opt_in_required_skips_contacts_without_opt_in(wsa, meta, monkeypatch, frozen_clock):
    from app.services import broadcasts
    monkeypatch.setattr(broadcasts, "start_in_background", lambda bid: None)
    await set_plan(wsa, "growth")
    await _set_setting(wsa, True)
    bid = await _seed(wsa, meta)
    phones = sorted(await _recipient_statuses(bid))
    await _set_contact_flags(wsa, {phones[0]: {"whatsapp_opt_in": True}, phones[1]: {"whatsapp_opt_in": False}})
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        from app.services.send_eligibility import classify
        c = await classify(db, tenant, uuid.UUID(bid))
    assert c["required"] is True
    assert len(c["eligible"]) == 1 and len(c["no_opt_in"]) == 3 and c["opted_out"] == []


async def test_pending_summary_shows_eligible_and_skipped_counts(wsa, meta, monkeypatch, frozen_clock):
    await set_plan(wsa, "growth")
    await _set_setting(wsa, True)
    bid = await _seed(wsa, meta)
    phones = sorted(await _recipient_statuses(bid))
    await _set_contact_flags(wsa, {phones[0]: {"whatsapp_opt_in": True}, phones[1]: {"opted_out": True}})
    r = await _run_as(wsa, "send_broadcast", {"broadcast_id": bid})
    assert r.status == "pending_approval"
    async with await db_session() as db:
        from app.models.ai_action import AiPendingAction
        row = (await db.execute(select(AiPendingAction).where(AiPendingAction.id == r.approval_id))).scalar_one()
    assert "1 eligible, 3 skipped (no opt-in / opted out" in row.summary
    assert "2 no opt-in, 1 opted out" in row.summary


async def test_manual_broadcast_route_still_sends_without_opt_in(wsa, meta, frozen_clock):
    """The manual route is unchanged: with the AI rule on, a contact without opt-in still gets the campaign."""
    await set_plan(wsa, "growth")
    await _set_setting(wsa, True)
    await _sync(wsa, meta, approved_template("promo_offer"))
    await _contacts(wsa, 2, prefix="91981000000")
    tpl = next(x for x in (await wsa.get("/templates")).json() if x["name"] == "promo_offer")
    r = await wsa.post("/broadcasts", json={"name": "Manual", "template_id": tpl["id"], "audience": {"type": "all_contacts"}, "send_now": True,
                                            "variable_mapping": {"body": {"1": {"source": "name"}, "2": {"source": "fixed", "value": "5%"}}}})
    assert r.status_code == 201, r.text
    from app.services import broadcasts
    await broadcasts.drain()
    statuses = await _recipient_statuses(r.json()["id"])
    assert set(statuses.values()) == {"sent"} or set(statuses.values()) <= {"sent", "pending", "delivered", "read"}
    assert "skipped" not in statuses.values()


@pytest.mark.parametrize("tool,args", [
    ("list_segments", {}),
    ("preview_segment", {"rules": []}),
    ("create_segment", {"name": "VIP", "rules": []}),
    ("get_ai_agent_settings", {}),
    ("update_ai_agent_settings", {"tone": "warm"}),
    ("add_knowledge_text", {"title": "Hours", "content": "We open at 10."}),
    ("create_broadcast_draft", {"name": "X", "template_id": str(uuid.uuid4())}),
])
async def test_new_tools_are_registered_and_validate_input(wsa, tool, args):
    from app.services.tools import REGISTRY
    assert tool in REGISTRY
    bad = await _run_as(wsa, tool, {**args, "unexpected": 1})
    assert bad.ok is False and bad.status == "error"  # extra fields are refused, nothing runs


async def test_update_ai_settings_never_switches_the_agent_on(wsa):
    r = await _run_as(wsa, "update_ai_agent_settings", {"tone": "playful", "handoff_keywords": ["human", " agent "]}, actor=Actor("user", None, "owner"))
    assert r.ok, r.message
    async with await db_session() as db:
        t = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
    ai = t.settings["ai"]
    assert ai["tone"] == "playful" and ai["handoff_keywords"] == ["human", "agent"]
    assert not ai.get("enabled")  # not switched on by the tool


async def test_create_broadcast_draft_never_sends(wsa, meta, monkeypatch, frozen_clock):
    from app.services import broadcasts
    started: list = []
    monkeypatch.setattr(broadcasts, "start_in_background", lambda bid: started.append(bid))
    await set_plan(wsa, "growth")
    await _sync(wsa, meta, approved_template("promo_offer"))
    await _contacts(wsa, 2, prefix="91982000000")
    tpl = next(x for x in (await wsa.get("/templates")).json() if x["name"] == "promo_offer")
    r = await _run_as(wsa, "create_broadcast_draft", {"name": "Draft", "template_id": tpl["id"]}, actor=Actor("user", None, "admin"))
    assert r.ok, r.message
    assert r.data["status"] == "draft" and started == []
    assert meta.sent == []


async def test_new_tools_respect_tenant_isolation(wsa, other, meta):
    await _run_as(wsa, "create_segment", {"name": "Mine", "rules": []}, actor=Actor("user", None, "admin"))
    seen = await _run_as(other, "list_segments", {})
    assert seen.ok and all(i["name"] != "Mine" for i in seen.data["items"])


async def test_preview_segment_returns_names_not_phone_numbers(wsa, meta, frozen_clock):
    await _contacts(wsa, 3, prefix="91983000000")
    r = await _run_as(wsa, "preview_segment", {"rules": []})
    assert r.ok and r.data["count"] >= 3
    assert all(not any(ch.isdigit() for ch in n) for n in r.data["sample_first_names"])
    assert "919830000" not in str(r.data)
