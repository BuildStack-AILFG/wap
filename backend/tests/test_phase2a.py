"""Phase 2A: AI tools layer (executor, approvals, audit log) and template autopilot (house rules, rejection fix, caps).

The model call is replaced by a fixed reply. Meta is the shared FakeMeta from conftest. Nothing is sent to a customer unless a
test approves a broadcast, and the broadcast background job is replaced by a recorder.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.ai_action import AiActionLog, AiPendingAction
from app.models.broadcast import Broadcast
from app.models.tenant import Tenant
from app.models.template import WhatsAppTemplate
from app.services import broadcasts
from app.services import template_autopilot as ta
from app.services.ai import agent as ai_agent
from app.services.tools import Actor, approve, execute, mask_args, reject
from tests.conftest import FROZEN_NOW, db_session
from tests.test_automation import _enable_ai
from tests.test_plans_admin import set_plan  # noqa: F401

GOOD = {"name": "order_update", "category": "UTILITY", "body": "Hi {{1}}, your order {{2}} has shipped.", "footer": "",
        "body_examples": ["Asha", "A12"]}


def model_replies(monkeypatch, *replies: str) -> list:
    """Return these replies in order (the last one repeats). Records every call."""
    calls: list = []
    queue = list(replies)

    async def complete(api_key, *, system, messages, model=None, max_tokens=700, provider="anthropic"):
        calls.append(system)
        return queue.pop(0) if len(queue) > 1 else queue[0]
    monkeypatch.setattr(ai_agent, "complete", complete)
    return calls


async def _tenant(ws) -> Tenant:
    async with await db_session() as db:
        return await db.get(Tenant, uuid.UUID(ws.tenant_id))


async def _run_as(ws, tool: str, args: dict, *, actor: Actor | None = None, force_approval: bool = False):
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(ws.tenant_id))
        return await execute(db, tenant, actor or Actor("system"), tool, args, force_approval=force_approval)


async def _broadcast(ws, status: str = "draft", recipients: int = 2) -> str:
    async with await db_session() as db:
        b = Broadcast(tenant_id=uuid.UUID(ws.tenant_id), name="Diwali offer", status=status, audience={}, total_recipients=recipients)
        db.add(b)
        await db.commit()
        return str(b.id)


async def _logs(ws) -> list[AiActionLog]:
    async with await db_session() as db:
        from sqlalchemy import select
        return list((await db.execute(select(AiActionLog).where(AiActionLog.tenant_id == uuid.UUID(ws.tenant_id)))).scalars().all())


async def _pending(ws) -> list[AiPendingAction]:
    async with await db_session() as db:
        from sqlalchemy import select
        return list((await db.execute(select(AiPendingAction).where(AiPendingAction.tenant_id == uuid.UUID(ws.tenant_id)))).scalars().all())


# ---- 1. Executor -------------------------------------------------------------------------------------------------------------

async def test_unknown_tool_and_bad_input_are_typed_errors_and_logged(wsa):
    r = await _run_as(wsa, "delete_everything", {})
    assert not r.ok and r.error_code == "unknown_tool"
    r = await _run_as(wsa, "get_roi_summary", {"days": 9999})
    assert not r.ok and r.error_code == "invalid_input"
    r = await _run_as(wsa, "get_roi_summary", {"days": 30, "extra": 1})
    assert r.error_code == "invalid_input"  # extra fields are refused, not ignored
    assert {row.error_code for row in await _logs(wsa)} == {"unknown_tool", "invalid_input"}


async def test_feature_gate_blocks_starter_and_allows_premium(wsa):
    await set_plan(wsa, "starter")
    r = await _run_as(wsa, "get_roi_summary", {"days": 7})
    assert not r.ok and r.error_code == "feature_not_included" and "roi dashboard" in r.message
    await set_plan(wsa, "premium")
    r = await _run_as(wsa, "get_roi_summary", {"days": 7})
    assert r.ok and "funnel" in r.data


async def test_role_check_applies_to_user_actors(wsa):
    bid = await _broadcast(wsa)
    r = await _run_as(wsa, "send_broadcast", {"broadcast_id": bid}, actor=Actor("user", None, "agent"), force_approval=False)
    assert not r.ok and r.error_code == "forbidden"


async def test_logs_mask_phone_numbers_and_secrets(wsa):
    args = {"to": "+91 98765 43210", "note": "call 9876543210 today", "api_key": "sk-ant-secret-123", "nested": {"phone": "919811112222"}}
    masked = mask_args(args)
    assert masked["to"] == "***" and masked["api_key"] == "***" and masked["nested"]["phone"] == "***"
    assert "9876543210" not in masked["note"] and masked["note"].endswith("10 today")
    await _run_as(wsa, "list_templates", {"status": "bogus-status"})  # refused input, still logged
    assert all("sk-ant-secret" not in json.dumps(row.args) for row in await _logs(wsa))


async def test_tenant_isolation_for_approvals(wsa, other, meta):
    bid = await _broadcast(wsa)
    r = await _run_as(wsa, "send_broadcast", {"broadcast_id": bid})
    assert r.status == "pending_approval"
    async with await db_session() as db:
        tenant_other = await db.get(Tenant, uuid.UUID(other.tenant_id))
        res = await approve(db, tenant_other, r.approval_id, Actor("user", None, "owner"))
    assert not res.ok and res.error_code == "not_found"


# ---- 2. Costly tools and approvals ------------------------------------------------------------------------------------------

async def test_costly_tool_never_runs_directly_and_approve_runs_once(wsa, monkeypatch):
    started: list = []
    monkeypatch.setattr(broadcasts, "start_in_background", lambda bid: started.append(str(bid)))
    bid = await _broadcast(wsa)
    r = await _run_as(wsa, "send_broadcast", {"broadcast_id": bid})
    assert r.status == "pending_approval" and started == []
    assert "Diwali offer" in (await _pending(wsa))[0].summary

    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        first = await approve(db, tenant, r.approval_id, Actor("user", None, "owner"))
        second = await approve(db, tenant, r.approval_id, Actor("user", None, "owner"))
    assert first.ok and first.data["status"] == "sending"
    assert second.ok and second.message == "Already done."  # a repeat returns the first answer, it does not run again
    assert started == [bid]
    assert (await _pending(wsa))[0].status == "executed"


async def test_reject_and_expired_approvals_never_run(wsa, monkeypatch):
    started: list = []
    monkeypatch.setattr(broadcasts, "start_in_background", lambda bid: started.append(bid))
    bid = await _broadcast(wsa)
    rejected = await _run_as(wsa, "send_broadcast", {"broadcast_id": bid})
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        assert (await reject(db, tenant, rejected.approval_id, Actor("user", None, "owner"))).ok
        after = await approve(db, tenant, rejected.approval_id, Actor("user", None, "owner"))
    assert not after.ok and after.error_code == "not_pending"

    expired = await _run_as(wsa, "send_broadcast", {"broadcast_id": bid})
    async with await db_session() as db:
        row = await db.get(AiPendingAction, expired.approval_id)
        row.expires_at = FROZEN_NOW - timedelta(minutes=1)
        await db.commit()
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        res = await approve(db, tenant, expired.approval_id, Actor("user", None, "owner"))
    assert not res.ok and res.error_code == "expired"
    assert started == []


async def test_send_broadcast_respects_the_monthly_recipient_quota(wsa, monkeypatch):
    monkeypatch.setattr(broadcasts, "start_in_background", lambda bid: None)
    await set_plan(wsa, "starter")  # 2,000 recipients a month
    bid = await _broadcast(wsa, recipients=2500)
    r = await _run_as(wsa, "send_broadcast", {"broadcast_id": bid})
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        res = await approve(db, tenant, r.approval_id, Actor("user", None, "owner"))
    assert not res.ok and res.error_code == "not_allowed" and "2000" in res.message


async def test_approval_endpoints_need_a_manager_and_the_plan(wsa, monkeypatch):
    await set_plan(wsa, "starter")
    assert (await wsa.get("/ai-actions/pending")).status_code == 402
    assert (await wsa.post("/templates/autopilot/draft", json={"goal": "Welcome new customers warmly"})).status_code == 402
    await set_plan(wsa, "premium")
    assert (await wsa.get("/ai-actions/pending")).status_code == 200
    assert (await wsa.get("/ai-actions/log")).status_code == 200


# ---- 3. House rules for drafts ----------------------------------------------------------------------------------------------

GOOD_BODY = "Hi {{1}}, your order {{2}} has shipped and arrives soon."


@pytest.mark.parametrize("kwargs,rule", [
    ({"body": "{{1}} your order has shipped", "body_examples": ["Asha"]}, "start or end"),
    ({"body": "Your order {{1}} has shipped {{2}}", "body_examples": ["A1", "Friday"]}, "start or end"),
    ({"body": "Hi {{1}}{{2}} has shipped", "body_examples": ["Asha", "A1"]}, "next to each other"),
    ({"body": "Hi {{1}}, order {{2}} shipped", "body_examples": ["Asha"]}, "sample value"),
    ({"body": "Hi {{1}}, order {{2}} shipped", "body_examples": ["Asha", "line\nbreak"]}, "newline"),
    ({"body": "Track it at bit.ly/xyz for {{1}}", "body_examples": ["A1"]}, "shortener"),
    ({"body": "Hi {{1}}, get 50% off today!", "body_examples": ["Asha"], "category": "UTILITY"}, "must be MARKETING"),
    ({"body": "Your order {{1}} has shipped", "body_examples": ["A1"], "category": "MARKETING"}, "must be UTILITY"),
    ({"body": "You have won a lottery prize", "body_examples": []}, "prohibited"),
    ({"body": "x" * 1025, "body_examples": []}, "1024"),
    ({"body": "Hi there", "body_examples": [], "category": "AUTHENTICATION"}, "category must be"),
])
def test_each_house_rule_fails_its_case(kwargs, rule):
    kwargs.setdefault("category", "MARKETING")
    problems = ta.check_draft(category=kwargs.pop("category"), footer=None, **kwargs)
    assert any(rule in p for p in problems), problems


def test_a_compliant_utility_draft_passes():
    assert ta.check_draft(category="UTILITY", body=GOOD_BODY, body_examples=["Asha", "A12"], footer=None) == []


async def test_generate_regenerates_once_then_gives_up(wsa, monkeypatch):
    await set_plan(wsa, "premium")
    await _enable_ai(wsa)
    bad = json.dumps({**GOOD, "body": "{{1}} order shipped"})
    calls = model_replies(monkeypatch, bad, json.dumps(GOOD))
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        draft = await ta.generate(db, tenant, "Tell customers their order shipped", "en", "UTILITY")
    assert draft["body"] == GOOD["body"] and len(calls) == 2 and "broke these rules" in calls[1]

    model_replies(monkeypatch, bad)
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        with pytest.raises(ta.DraftError):
            await ta.generate(db, tenant, "Tell customers their order shipped", "en", "UTILITY")


# ---- 4. Draft tool and submit tool ------------------------------------------------------------------------------------------

async def test_draft_is_saved_as_draft_and_never_submitted(wsa, meta, monkeypatch):
    await set_plan(wsa, "premium")
    await _enable_ai(wsa)
    model_replies(monkeypatch, json.dumps(GOOD))
    r = await wsa.post("/templates/autopilot/draft", json={"goal": "Tell customers their order shipped", "language": "en", "category_hint": "UTILITY"})
    assert r.status_code == 200 and r.json()["data"]["status"] == "draft"
    got = next(t for t in (await wsa.get("/templates")).json() if t["name"] == "order_update")
    assert got["status"] == "draft"
    assert not any(c["method"] == "POST" and c["path"].endswith("/message_templates") for c in meta.calls)


async def test_submit_from_ask_mode_waits_for_approval(wsa, meta, monkeypatch):
    await set_plan(wsa, "premium")
    await _enable_ai(wsa)
    model_replies(monkeypatch, json.dumps(GOOD))
    d = (await wsa.post("/templates/autopilot/draft", json={"goal": "Tell customers their order shipped", "category_hint": "UTILITY"})).json()["data"]
    r = await _run_as(wsa, "submit_template", {"template_id": d["template_id"]}, actor=Actor("ai"), force_approval=True)
    assert r.status == "pending_approval"
    assert not any(c["method"] == "POST" and c["path"].endswith("/message_templates") for c in meta.calls)


# ---- 5. Rejection hook: autopilot on a Meta rejection -----------------------------------------------------------------------

async def _rejected(wsa, name: str, reason: str | None = None, create: bool = True) -> str:
    """Create the template as a draft (once), then send Meta's REJECTED status for it.

    The webhook de-duplicates on (template id, event, reason) across the whole table, so each call gets a unique id and reason
    unless the test passes one; otherwise a later test's delivery would be dropped as a repeat.
    """
    unique = uuid.uuid4().hex[:8]
    reason = reason or f"INVALID_FORMAT_{unique}"
    tid = None
    if create:
        r = await wsa.post("/templates", json={"name": name, "category": "UTILITY", "body": "Hi {{1}}, order {{2}} shipped today.",
                                               "body_examples": ["Asha", "A12"], "submit": False})
        assert r.status_code == 201, r.text
        tid = r.json()["id"]
    payload = {"object": "whatsapp_business_account", "entry": [{"id": wsa.account["waba_id"], "changes": [{"field": "message_template_status_update", "value": {
        "event": "REJECTED", "reason": reason, "message_template_id": f"m_{name}_{unique}", "message_template_name": name, "message_template_language": "en"}}]}]}
    assert (await wsa.webhook(payload)).status_code == 200
    if tid is None:
        tid = next(t["id"] for t in (await wsa.get("/templates")).json() if t["name"] == name)
    return tid


async def test_tenant_without_autopilot_is_unchanged_by_a_rejection(wsa, monkeypatch):
    await set_plan(wsa, "starter")
    calls = model_replies(monkeypatch, json.dumps(GOOD))
    await _rejected(wsa, "order_update")
    names = [t["name"] for t in (await wsa.get("/templates")).json()]
    assert names == ["order_update"]  # only the template the user made; no fix was drafted
    assert calls == [] and "template_autopilot" not in ((await _tenant(wsa)).settings or {})


async def test_rejection_in_ask_mode_drafts_a_fix_and_waits_for_approval(wsa, meta, monkeypatch):
    await set_plan(wsa, "premium")
    await _enable_ai(wsa)
    model_replies(monkeypatch, json.dumps(GOOD))
    await _rejected(wsa, "order_update")
    names = [t["name"] for t in (await wsa.get("/templates")).json()]
    assert "order_update_v2" in names
    pend = (await wsa.get("/ai-actions/pending")).json()["items"]
    assert len(pend) == 1 and pend[0]["tool"] == "submit_template"
    assert not any(c["method"] == "POST" and c["path"].endswith("/message_templates") for c in meta.calls)

    ok = await wsa.post(f"/ai-actions/{pend[0]['id']}/approve")
    assert ok.status_code == 200 and ok.json()["ok"]
    assert any(c["method"] == "POST" and c["path"].endswith("/message_templates") for c in meta.calls)
    again = await wsa.post(f"/ai-actions/{pend[0]['id']}/approve")
    assert again.status_code in {200, 409}  # a repeat never submits twice
    assert sum(1 for c in meta.calls if c["method"] == "POST" and c["path"].endswith("/message_templates")) == 1


async def test_rejection_in_auto_mode_resubmits_directly(wsa, meta, monkeypatch):
    await set_plan(wsa, "premium")
    await _enable_ai(wsa)
    assert (await wsa.put("/templates/autopilot/settings", json={"mode": "auto"})).status_code == 200
    model_replies(monkeypatch, json.dumps(GOOD))
    await _rejected(wsa, "order_update")
    assert any(c["method"] == "POST" and c["path"].endswith("/message_templates") for c in meta.calls)
    assert (await wsa.get("/ai-actions/pending")).json()["items"] == []


async def test_attempt_cap_stops_after_two_fixes(wsa, meta, monkeypatch):
    await set_plan(wsa, "premium")
    await _enable_ai(wsa)
    await wsa.put("/templates/autopilot/settings", json={"mode": "auto"})
    model_replies(monkeypatch, json.dumps(GOOD))
    await _rejected(wsa, "order_update", reason="R1")
    await _rejected(wsa, "order_update", reason="R2", create=False)
    await _rejected(wsa, "order_update", reason="R3", create=False)
    names = [t["name"] for t in (await wsa.get("/templates")).json()]
    assert "order_update_v2" in names and "order_update_v3" in names and "order_update_v4" not in names
    log = (await wsa.get("/ai-actions/log")).json()["items"]
    assert any(row["error_code"] == "attempt_cap" for row in log)


async def test_daily_cap_stops_all_fixes_for_the_day(wsa, meta, monkeypatch):
    await set_plan(wsa, "premium")
    await _enable_ai(wsa)
    today = FROZEN_NOW.date().isoformat()
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        tenant.settings = {**(tenant.settings or {}), "template_autopilot": {"mode": "auto", "day": today, "today": ta.MAX_PER_TENANT_PER_DAY}}
        await db.commit()
    model_replies(monkeypatch, json.dumps(GOOD))
    await _rejected(wsa, "order_update")
    assert "order_update_v2" not in [t["name"] for t in (await wsa.get("/templates")).json()]
    assert any(row["error_code"] == "daily_cap" for row in (await wsa.get("/ai-actions/log")).json()["items"])


async def test_log_never_stores_the_ai_key(wsa, monkeypatch):
    await set_plan(wsa, "premium")
    await _enable_ai(wsa)
    model_replies(monkeypatch, json.dumps(GOOD))
    await _rejected(wsa, "order_update")
    text = json.dumps((await wsa.get("/ai-actions/log")).json())
    assert "sk-ant-test-key" not in text


@pytest.fixture(autouse=True)
def _frozen_clock(frozen_clock):
    """Every test in this file runs at the shared frozen time (tests/conftest.py FROZEN_NOW)."""
    yield
