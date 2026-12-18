"""Phase 0.1: the remaining AI entry points respect the plan's ai_agent switch, and hidden plans can't be bought by owners.

Every "Free" case below keeps an own AI key on the workspace (set while on trial, then the workspace lapses to Free), so the only
thing stopping AI is the plan check. Each "Starter" case shows the same call still works when the plan includes AI.
"""

from __future__ import annotations

import uuid
from zoneinfo import ZoneInfo

import pytest

from app.models.tenant import Tenant
from app.services import scheduler
from app.services import team_hub
from app.services.ai import agent as ai_agent
from tests.conftest import db_session
from tests.test_automation import _enable_ai, texts
from tests.test_followups import _contact_id, _enroll, _enrollments, _sequence
from tests.test_plans_admin import admin_emails, set_plan  # noqa: F401 (fixture)

AGENT_JSON = '{"reply": "ok", "confidence": 0.9, "lead_score": "hot", "score_reason": "Asked to buy."}'


def counting_llm(monkeypatch, reply: str) -> list:
    """Replace the model call with a fixed reply and return the list that records every call."""
    calls: list = []

    async def complete(api_key, *, system, messages, model=None, max_tokens=700, provider="anthropic"):
        calls.append(system)
        return reply
    monkeypatch.setattr(ai_agent, "complete", complete)
    return calls


async def _free_with_own_key(ws) -> None:
    await set_plan(ws, "trial")
    await _enable_ai(ws)
    await set_plan(ws, "free")


async def _starter_with_own_key(ws) -> None:
    await set_plan(ws, "starter")
    await _enable_ai(ws)


# ---- 1. AI entry points -----------------------------------------------------------------------------------------------------

async def test_followup_ai_step_makes_no_model_call_on_free(wsa, meta, monkeypatch):
    await wsa.inbound("Is the 2BHK in Baner still available?")
    await _free_with_own_key(wsa)
    calls = counting_llm(monkeypatch, "Hi Asha! Want the floor plan?")
    seq = await _sequence(wsa, [{"kind": "ai", "delay_minutes": 0, "instructions": "Offer the floor plan."}])
    await _enroll(wsa, seq["id"], await _contact_id(wsa))
    meta.sent.clear()
    await scheduler.tick()
    assert calls == [] and texts(meta) == []  # no model call, and no AI text sent (no backup text on this step)


async def test_followup_ai_step_sends_its_backup_text_on_free(wsa, meta, monkeypatch):
    await wsa.inbound("Is the 2BHK in Baner still available?")
    await _free_with_own_key(wsa)
    calls = counting_llm(monkeypatch, "Should not be used")
    seq = await _sequence(wsa, [{"kind": "ai", "delay_minutes": 0, "instructions": "x", "text": "Hi {{name}}, still interested?"}])
    await _enroll(wsa, seq["id"], await _contact_id(wsa))
    meta.sent.clear()
    await scheduler.tick()
    assert calls == [] and len(texts(meta)) == 1 and "Should not be used" not in texts(meta)[0]


async def test_followup_ai_step_runs_on_starter(wsa, meta, monkeypatch):
    await wsa.inbound("Is the 2BHK in Baner still available?")
    await _starter_with_own_key(wsa)
    calls = counting_llm(monkeypatch, "Hi Asha! Want the floor plan?")
    seq = await _sequence(wsa, [{"kind": "ai", "delay_minutes": 0, "instructions": "Offer the floor plan."}])
    await _enroll(wsa, seq["id"], await _contact_id(wsa))
    meta.sent.clear()
    await scheduler.tick()
    assert len(calls) == 1 and texts(meta) == ["Hi Asha! Want the floor plan?"]


async def test_lead_scoring_on_demand_makes_no_model_call_on_free(wsa, meta, monkeypatch):
    await wsa.inbound("I want to buy the 3BHK")
    await _free_with_own_key(wsa)
    calls = counting_llm(monkeypatch, AGENT_JSON)
    r = await wsa.post(f"/contacts/{await _contact_id(wsa)}/score")
    assert calls == [] and r.status_code == 409
    assert "isn't included in this plan" in r.json()["detail"]["error"]


async def test_lead_scoring_on_demand_runs_on_starter(wsa, meta, monkeypatch):
    await wsa.inbound("I want to buy the 3BHK")
    await _starter_with_own_key(wsa)
    calls = counting_llm(monkeypatch, AGENT_JSON)
    r = await wsa.post(f"/contacts/{await _contact_id(wsa)}/score")
    assert r.status_code == 200 and r.json()["lead_score"] == "hot" and len(calls) == 1


async def test_team_hub_ai_command_is_skipped_on_free(wsa, monkeypatch):
    await _free_with_own_key(wsa)
    calls = counting_llm(monkeypatch, '{"command": "today"}')
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        assert await team_hub._ai_command(tenant, "what do I have today", ZoneInfo("Asia/Kolkata"), db) is None
    assert calls == []  # the keyword commands still answer on Free, just without AI


async def test_team_hub_ai_command_runs_on_starter(wsa, monkeypatch):
    await _starter_with_own_key(wsa)
    calls = counting_llm(monkeypatch, '{"command": "today"}')
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        assert await team_hub._ai_command(tenant, "what do I have today", ZoneInfo("Asia/Kolkata"), db) == {"command": "today"}
    assert len(calls) == 1


async def test_template_ai_draft_is_402_on_free(wsa, monkeypatch):
    await _free_with_own_key(wsa)
    calls = counting_llm(monkeypatch, '{"name": "diwali_sale", "body": "Hi {{1}}, enjoy {{2}} off!"}')
    r = await wsa.post("/templates/ai-draft", json={"description": "Announce our Diwali sale with a discount"})
    assert r.status_code == 402 and r.json()["detail"]["feature"] == "ai_agent" and r.json()["detail"]["upgrade"] is True
    assert calls == []


async def test_template_ai_draft_works_on_starter(wsa, monkeypatch):
    await _starter_with_own_key(wsa)
    calls = counting_llm(monkeypatch, '{"name": "diwali_sale", "body": "Hi {{1}}, enjoy {{2}} off!", "footer": "", "body_examples": ["Asha", "20%"]}')
    r = await wsa.post("/templates/ai-draft", json={"description": "Announce our Diwali sale with a discount"})
    assert r.status_code == 200 and r.json()["name"] == "diwali_sale" and len(calls) == 1


# ---- 2. hidden plans can't be bought by owners -------------------------------------------------------------------------------

@pytest.mark.parametrize("plan_id", ["scale", "enterprise"])
async def test_owner_cannot_quote_or_order_a_hidden_plan(wsa, plan_id):
    body = {"plan_id": plan_id, "interval": "monthly"}
    r = await wsa.post("/billing/quote", json=body)
    assert r.status_code == 403 and r.json()["detail"]["error"] == "This plan is not available yet."
    r = await wsa.post("/billing/checkout", json=body)
    assert r.status_code == 403 and r.json()["detail"]["error"] == "This plan is not available yet."


@pytest.mark.parametrize("plan_id", ["starter", "growth", "pro", "premium"])
async def test_public_plans_can_still_be_quoted(wsa, plan_id):
    r = await wsa.post("/billing/quote", json={"plan_id": plan_id, "interval": "monthly"})
    assert r.status_code == 200, r.text


async def test_platform_admin_can_quote_and_assign_hidden_plans(ws, other, admin_emails):  # noqa: F811
    admin_emails(ws.email)
    assert (await ws.post("/billing/quote", json={"plan_id": "pro", "interval": "monthly"})).status_code == 200
    r = await ws.patch(f"/admin/workspaces/{other.tenant_id}", json={"plan_id": "pro"})
    assert r.status_code == 200 and r.json()["plan_id"] == "pro"
    assert (await other.get("/auth/me")).json()["workspace"]["features"]["copilot"] is True


# ---- 3. migration 0004 is frozen -------------------------------------------------------------------------------------------

def test_migration_0004_does_not_read_the_live_plan_catalogue():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0004_plan_features_admin.py").read_text(encoding="utf-8")
    assert "from app.services.plan_catalog" not in src and "import PLANS" not in src  # a migration must keep the values it was written with, not whatever the catalogue says today
    from importlib import util
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0004_plan_features_admin.py"
    spec = util.spec_from_file_location("m0004", path)
    mod = util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert [p["id"] for p in mod._PLANS_AT_0004] == ["free", "trial", "starter", "growth", "scale", "enterprise"]
    assert mod._PLANS_AT_0004[2]["price_monthly"] == 79900 and mod._PLANS_AT_0004[3]["quotas"]["max_contacts"] == 10000
