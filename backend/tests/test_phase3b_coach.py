"""Phase 3B Part 3: the AI coach. Model calls are mocked. These tests use the real clock (the webhook stamps messages with it)
and pass explicit `now` values where the time matters."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.models.coach import CoachReport, CoachSuggestion
from app.models.tenant import Tenant
from app.services import ai_coach
from app.services.ai import agent as ai_agent
from app.services.ai import knowledge
from app.services.automation import dispatcher  # noqa: F401 (keeps the AI reply path imported)
from tests.conftest import db_session
from tests.test_automation import _enable_ai
from tests.test_plans_admin import set_plan

THEMES = {"themes": [{"label": "Delivery to other cities", "questions": [1, 2]}, {"label": "Opening hours", "questions": [3]}]}
FAQS = {"faqs": [{"theme": 1, "answer": "We deliver to most cities in 3 to 5 days. [add the cities you cover]"},
                 {"theme": 2, "answer": "[add opening hours]"}]}


def make_llm(monkeypatch, *, support_handoff: bool = True):
    """Support replies say they do not know (flagged). The coach's two prompts get themed JSON. Every call is recorded."""
    calls: list[dict] = []

    async def complete(api_key, *, system, messages, model=None, max_tokens=700, provider="anthropic"):
        calls.append({"system": system, "messages": messages})
        if "group customer questions" in system:
            return json.dumps(THEMES)
        if "draft FAQ answers" in system:
            return json.dumps(FAQS)
        return json.dumps({"reply": "I don't know that one.", "handoff": support_handoff, "confidence": 0.1, "collected": {}, "options": []})

    monkeypatch.setattr(ai_agent, "complete", complete)
    return calls


async def _ask(wsa, text: str, from_: str, name: str = "Asha") -> None:
    await wsa.inbound(text, from_=from_, name=name)


async def _seed_questions(wsa, monkeypatch):
    await set_plan(wsa, "pro")
    await _enable_ai(wsa)
    calls = make_llm(monkeypatch)
    await _ask(wsa, "Do you deliver to Jaipur?", "919800000001", name="Asha Rao")
    await _ask(wsa, "Can you deliver to Udaipur, call me on 9811122333 or mail asha@example.com", "919800000002", name="Ravi Kumar")
    await _ask(wsa, "What time do you open on Sunday?", "919800000003", name="Meera")
    support_calls = len([c for c in calls if "group customer questions" not in c["system"] and "draft FAQ answers" not in c["system"]])
    assert support_calls >= 3  # the AI replied to each question, and the replies were flagged
    return calls


async def _tid(ws) -> uuid.UUID:
    return uuid.UUID(ws.tenant_id)


async def _knowledge_count(ws) -> int:
    async with await db_session() as db:
        return await knowledge.count_sources(db, await _tid(ws))


# ---- gating -----------------------------------------------------------------------------------------------------------------

async def test_starter_and_growth_get_402_on_every_coach_route(wsa):
    for plan in ("starter", "growth"):
        await set_plan(wsa, plan)
        assert (await wsa.get("/ai-coach/reports/latest")).status_code == 402, plan
        assert (await wsa.get("/ai-coach/reports")).status_code == 402, plan
        assert (await wsa.post("/ai-coach/run")).status_code == 402, plan


async def test_pro_and_premium_get_200(wsa):
    for plan in ("pro", "premium"):
        await set_plan(wsa, plan)
        r = await wsa.get("/ai-coach/reports/latest")
        assert r.status_code == 200 and r.json() == {"report": None}, plan


# ---- masking and the AI-call cap -----------------------------------------------------------------------------------------

async def test_phone_numbers_and_names_are_masked_before_any_model_call(wsa, meta, monkeypatch):
    calls = await _seed_questions(wsa, monkeypatch)
    r = await wsa.post("/ai-coach/run")
    assert r.status_code == 200, r.text
    coach = [c for c in calls if "group customer questions" in c["system"]]
    assert len(coach) == 1
    sent = coach[0]["messages"][0]["content"]
    assert "9811122333" not in sent and "asha@example.com" not in sent
    assert "Ravi Kumar" not in sent and "Asha Rao" not in sent
    assert "[number]" in sent and "[email]" in sent
    everything = " ".join(c["messages"][0]["content"] for c in calls if "draft FAQ answers" in c["system"] or "group customer" in c["system"])
    assert "Ravi" not in everything and "Asha" not in everything


async def test_at_most_two_model_calls_per_week_and_no_second_report(wsa, meta, monkeypatch):
    calls = await _seed_questions(wsa, monkeypatch)
    await wsa.post("/ai-coach/run")
    coach_calls = [c for c in calls if "group customer questions" in c["system"] or "draft FAQ answers" in c["system"]]
    assert len(coach_calls) == 2 == ai_coach.MAX_AI_CALLS_PER_WEEK
    before = len(calls)
    again = await wsa.post("/ai-coach/run")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "already_this_week"
    assert len(calls) == before  # a second run in the same week makes no model call at all


# ---- the report -----------------------------------------------------------------------------------------------------------

async def test_report_has_themes_counts_slow_replies_and_handling_share(wsa, meta, monkeypatch):
    await _seed_questions(wsa, monkeypatch)
    r = await wsa.post("/ai-coach/run")
    data = r.json()["report"]["data"]
    assert data["themes"][0]["label"] == "Delivery to other cities" and data["themes"][0]["count"] == 2
    assert data["flagged_replies"] == 3
    assert data["handling"]["ai_messages"] >= 3 and data["handling"]["ai_share"] is not None
    assert "median_first_reply_minutes" in data["slow_replies"] and "unanswered_over_2h" in data["slow_replies"]


async def test_unanswered_and_slow_replies_are_measured_over_the_window(wsa, meta, monkeypatch):
    await _seed_questions(wsa, monkeypatch)
    await wsa.put("/ai/config", json={"enabled": False})  # a customer writes and nobody answers
    await _ask(wsa, "Do you have a store in Pune?", "919800000050")
    await wsa.put("/ai/config", json={"enabled": True})
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        later = datetime.now(timezone.utc) + timedelta(hours=3)  # the last customer message is now more than two hours old
        data, _ = await ai_coach.analyze(db, tenant, later)
    assert data["slow_replies"]["unanswered_over_2h"] >= 1
    assert data["conversations"] >= 3


def test_flagged_reply_rule_uses_handoff_confidence_and_dont_know():
    assert ai_coach.DONT_KNOW.search("Sorry, I don't know the answer to that")
    assert ai_coach.DONT_KNOW.search("I'm not sure about the delivery time")
    assert not ai_coach.DONT_KNOW.search("Delivery takes 3 days")


# ---- suggestions: nothing applied without acceptance ------------------------------------------------------------------

async def test_suggestions_are_drafts_and_nothing_reaches_the_knowledge_base_until_accepted(wsa, meta, monkeypatch):
    await _seed_questions(wsa, monkeypatch)
    before = await _knowledge_count(wsa)
    r = await wsa.post("/ai-coach/run")
    suggestions = r.json()["report"]["suggestions"]
    assert suggestions and all(s["status"] == "draft" for s in suggestions)
    assert await _knowledge_count(wsa) == before


async def test_dismiss_leaves_the_knowledge_base_alone(wsa, meta, monkeypatch):
    await _seed_questions(wsa, monkeypatch)
    sid = (await wsa.post("/ai-coach/run")).json()["report"]["suggestions"][0]["id"]
    before = await _knowledge_count(wsa)
    r = await wsa.post(f"/ai-coach/suggestions/{sid}/dismiss")
    assert r.status_code == 200 and r.json()["status"] == "dismissed"
    assert await _knowledge_count(wsa) == before
    assert (await wsa.post(f"/ai-coach/suggestions/{sid}/accept")).status_code == 409


async def test_edit_then_accept_goes_through_the_executor_into_knowledge(wsa, meta, monkeypatch):
    await _seed_questions(wsa, monkeypatch)
    sid = (await wsa.post("/ai-coach/run")).json()["report"]["suggestions"][0]["id"]
    before = await _knowledge_count(wsa)
    edited = await wsa.patch(f"/ai-coach/suggestions/{sid}", json={"content": "Q: Delivery\nA: We deliver to Jaipur and Udaipur in 2 days."})
    assert edited.status_code == 200
    acc = await wsa.post(f"/ai-coach/suggestions/{sid}/accept")
    assert acc.status_code == 200 and acc.json()["status"] == "accepted", acc.text
    assert await _knowledge_count(wsa) == before + 1
    assert (await wsa.post(f"/ai-coach/suggestions/{sid}/accept")).status_code == 409  # decided once only


async def test_accept_respects_the_knowledge_source_limit(wsa, meta, monkeypatch):
    await _seed_questions(wsa, monkeypatch)
    sid = (await wsa.post("/ai-coach/run")).json()["report"]["suggestions"][0]["id"]
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        tenant.quotas_override = {"max_knowledge_sources": 0}
        await db.commit()
    r = await wsa.post(f"/ai-coach/suggestions/{sid}/accept")
    assert r.status_code == 409 and r.json()["detail"]["code"]
    async with await db_session() as db:
        s = await db.get(CoachSuggestion, uuid.UUID(sid))
        assert s.status == "draft"


# ---- the weekly job --------------------------------------------------------------------------------------------------------

async def test_the_weekly_job_runs_once_on_monday_morning_local_time(wsa, meta, monkeypatch):
    await _seed_questions(wsa, monkeypatch)
    ist = timezone(timedelta(hours=5, minutes=30))
    monday_10 = datetime(2026, 12, 28, 10, 0, tzinfo=ist)   # a Monday, 10:00 IST
    tuesday_10 = datetime(2026, 12, 29, 10, 0, tzinfo=ist)
    monday_8 = datetime(2026, 12, 28, 8, 0, tzinfo=ist)
    from app.db import session as db_session_mod
    assert await ai_coach.run_due(db_session_mod.async_session_factory, now=tuesday_10) == 0
    assert await ai_coach.run_due(db_session_mod.async_session_factory, now=monday_8) == 0
    assert await ai_coach.run_due(db_session_mod.async_session_factory, now=monday_10) >= 1  # this workspace, plus any others in the test database
    assert await ai_coach.run_due(db_session_mod.async_session_factory, now=monday_10) == 0  # one report per workspace per week
    async with await db_session() as db:
        n = (await db.execute(select(func.count()).select_from(CoachReport).where(CoachReport.tenant_id == await _tid(wsa)))).scalar_one()
        assert n == 1


async def test_the_job_skips_plans_without_the_ai_coach(wsa, meta, monkeypatch):
    await _seed_questions(wsa, monkeypatch)
    await set_plan(wsa, "starter")
    from app.db import session as db_session_mod
    ist = timezone(timedelta(hours=5, minutes=30))
    assert await ai_coach.run_due(db_session_mod.async_session_factory, now=datetime(2026, 12, 28, 10, 0, tzinfo=ist)) == 0


async def test_without_any_model_key_the_report_still_builds_from_the_fallback(wsa, meta, monkeypatch):
    await set_plan(wsa, "pro")
    await _enable_ai(wsa)
    make_llm(monkeypatch)
    await _ask(wsa, "Do you deliver to Jaipur?", "919800000009")
    monkeypatch.setattr(ai_agent, "connection", lambda tenant: (_ for _ in ()).throw(ai_agent.AIUnavailable("no key")))
    r = await wsa.post("/ai-coach/run")
    assert r.status_code == 200, r.text
    data = r.json()["report"]["data"]
    assert data["ai_calls"] == 0 and data["themes"]  # the fallback groups identical questions; no model call was made
