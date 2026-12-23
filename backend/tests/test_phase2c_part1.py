"""Phase 2C Part 1: propose/accept/discard, template cap in go-live, scheduler end to end, FAQ review rule,
template limit, platform AI cap, and PDF price-list limits."""
from __future__ import annotations

import base64
import io
import json
import uuid
from datetime import datetime, timezone

import pytest
from pypdf import PdfWriter
from sqlalchemy import select

from app.models.onboarding import OnboardingItem, OnboardingRun
from app.models.tenant import Tenant
from app.services import entitlements, scheduler
from app.services.ai import agent as ai_agent
from app.services.onboarding import AI_CALLS_SETTING, MAX_AI_CALLS_PER_RUN, OnboardingError, generate, golive
from app.services.onboarding import inputs as inp
from app.services.tools.core import Actor
from tests.conftest import db_session
from tests.test_plans_admin import set_plan
from tests.test_phase2b_onboarding import _drive, _new_run

NOW = datetime(2026, 12, 18, 4, 30, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _frozen(frozen_clock):
    yield


@pytest.fixture(autouse=True)
async def _no_platform_setting_left_behind():
    """Platform settings are not reset between tests, so remove the AI cap setting this file may set."""
    yield
    from app.models.platform import PlatformSetting
    async with await db_session() as db:
        row = await db.get(PlatformSetting, AI_CALLS_SETTING)
        if row is not None:
            await db.delete(row)
            await db.commit()


async def _clear_reviews(run_id: str) -> None:
    """Owner has reviewed the price and policy items (their go-live gate)."""
    async with await db_session() as db:
        for i in (await db.execute(select(OnboardingItem).where(OnboardingItem.run_id == uuid.UUID(run_id)))).scalars().all():
            if i.type in {"price", "policy"}:
                i.status = "edited"
        await db.commit()


def _fake_ai(monkeypatch, reply: dict, calls: list | None = None):
    async def complete(key, **kw):
        if calls is not None:
            calls.append(kw)
        return json.dumps(reply)
    monkeypatch.setattr(ai_agent, "complete", complete)
    monkeypatch.setattr(ai_agent, "connection", lambda tenant: ai_agent.AIConn(key="k", model="m", provider="anthropic", own=True))

    async def meter(db, tenant, own):
        return None
    monkeypatch.setattr(ai_agent, "_meter", meter)


async def _items(run_id: str, type_: str | None = None) -> list[OnboardingItem]:
    async with await db_session() as db:
        q = select(OnboardingItem).where(OnboardingItem.run_id == uuid.UUID(run_id))
        if type_:
            q = q.where(OnboardingItem.type == type_)
        return list((await db.execute(q)).scalars().all())


async def _ready_run(ws, industry="salon_spa") -> str:
    await set_plan(ws, "pro")
    run_id = await _new_run(ws, consent=False, website_url=None, answers={}, upload=None, industry=industry)
    await _drive(ws, run_id)
    return run_id


# ---- Tell the AI what to change ----------------------------------------------------------------------------------------------

async def test_propose_never_changes_the_item_until_accepted(wsa, monkeypatch):
    _fake_ai(monkeypatch, {"tone": "playful and short"})
    run_id = await _ready_run(wsa)
    agent = (await _items(run_id, "agent_settings"))[0]
    before = dict(agent.payload)
    r = await wsa.post(f"/onboarding/items/{agent.id}/change", json={"instruction": "make it more playful"})
    assert r.status_code == 200, r.text
    assert r.json()["proposed"] == {"tone": "playful and short"}
    assert (await _items(run_id, "agent_settings"))[0].payload == {**before, "proposed": {"tone": "playful and short"}}  # stored, not applied
    assert "tone" in before and before["tone"] != "playful and short"


async def test_accept_merges_the_proposal_and_discard_drops_it(wsa, monkeypatch):
    _fake_ai(monkeypatch, {"tone": "playful and short"})
    run_id = await _ready_run(wsa)
    agent = (await _items(run_id, "agent_settings"))[0]
    await wsa.post(f"/onboarding/items/{agent.id}/change", json={"instruction": "make it more playful"})
    r = await wsa.post(f"/onboarding/items/{agent.id}/accept")
    assert r.status_code == 200
    got = (await _items(run_id, "agent_settings"))[0]
    assert got.payload["tone"] == "playful and short" and "proposed" not in got.payload and got.status == "edited"
    await wsa.post(f"/onboarding/items/{agent.id}/change", json={"instruction": "more formal please"})
    r2 = await wsa.post(f"/onboarding/items/{agent.id}/discard")
    assert r2.status_code == 200
    kept = (await _items(run_id, "agent_settings"))[0]
    assert "proposed" not in kept.payload and kept.payload["tone"] == "playful and short"


async def test_accept_without_a_proposal_is_refused(wsa):
    run_id = await _ready_run(wsa)
    agent = (await _items(run_id, "agent_settings"))[0]
    assert (await wsa.post(f"/onboarding/items/{agent.id}/accept")).status_code == 409


async def test_ai_change_requests_count_against_the_cap(wsa, monkeypatch):
    calls: list = []
    _fake_ai(monkeypatch, {"tone": "x"}, calls)
    run_id = await _ready_run(wsa)
    agent = (await _items(run_id, "agent_settings"))[0]
    async with await db_session() as db:
        run_row = await db.get(OnboardingRun, uuid.UUID(run_id))
        await entitlements.set_setting(db, AI_CALLS_SETTING, run_row.ai_calls_used + 1)  # room for exactly one more call
        await db.commit()
    before = len(calls)
    first = await wsa.post(f"/onboarding/items/{agent.id}/change", json={"instruction": "change tone now"})
    assert first.status_code == 200
    second = await wsa.post(f"/onboarding/items/{agent.id}/change", json={"instruction": "change tone again"})
    assert second.status_code == 422  # the cap is reached, so no model call is made
    assert len(calls) == before + 1


# ---- platform AI cap ------------------------------------------------------------------------------------------------------------

async def test_ai_cap_is_a_platform_setting_with_default_six(wsa):
    await set_plan(wsa, "pro")
    async with await db_session() as db:
        assert await generate.ai_call_cap(db) == MAX_AI_CALLS_PER_RUN == 6
        await entitlements.set_setting(db, AI_CALLS_SETTING, 2)
        await db.commit()
        assert await generate.ai_call_cap(db) == 2
    r = await wsa.get("/onboarding/current")
    assert r.status_code == 200
    run_id = await _new_run(wsa, consent=False, website_url=None, answers={}, upload=None, industry="clinic")
    cur = (await wsa.get("/onboarding/current")).json()["run"]
    assert cur["ai_calls_cap"] == 2 and cur["id"] == run_id


# ---- go-live rules ------------------------------------------------------------------------------------------------------------

async def test_apply_everything_leaves_review_faqs_as_drafts_and_says_how_many(wsa, meta, monkeypatch):
    await set_plan(wsa, "pro")
    from app.services.playbooks import faq_topic_names, get as _pb
    _fake_ai(monkeypatch, {"faq": {t: "We are happy to help, just ask." for t in faq_topic_names(_pb("salon_spa"))}})  # AI drafts (O5: no AI = retry item)
    run_id = await _new_run(wsa, consent=False, website_url=None,
                            answers={"prices": "Haircut 300", "policy": "Refund in 24h"}, upload=None, industry="salon_spa")
    await _drive(wsa, run_id)
    async with await db_session() as db:
        for i in (await db.execute(select(OnboardingItem).where(OnboardingItem.run_id == uuid.UUID(run_id)))).scalars().all():
            if i.type in {"price", "policy"}:
                i.status = "edited"
        await db.commit()
    review = [f for f in await _items(run_id, "faq") if f.status == "needs_review"]
    assert review, "the salon playbook has FAQ topics the owner did not answer"
    r = await wsa.post(f"/onboarding/runs/{run_id}/go-live", json={"scope": "all"})
    assert r.status_code == 200, r.text
    assert r.json()["faqs_left_for_review"] == len(review)
    left = [f for f in await _items(run_id, "faq") if f.status == "needs_review"]
    assert len(left) == len(review)  # still drafts, nothing applied from them


async def test_template_limit_marks_extra_templates_won_t_fit(wsa, monkeypatch):
    await set_plan(wsa, "pro", quotas_override={"max_templates": 1})
    run_id = await _new_run(wsa, consent=False, website_url=None, answers={"prices": "x", "policy": "y"}, upload=None, industry="clinic")
    await _drive(wsa, run_id)
    await _clear_reviews(run_id)
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        summary = await golive.apply(db, tenant, Actor("user", None, "owner"),
                                     await db.get(OnboardingRun, uuid.UUID(run_id)), "all", now=NOW)
    tpls = await _items(run_id, "template")
    fitted = [i for i in tpls if i.status != "wont_fit"]
    assert len(fitted) == 1  # the limit of one template: the first fits, the rest are marked
    assert all("template limit" in i.why for i in tpls if i.status == "wont_fit")
    assert len(tpls) > 1
    assert summary["applied"] and "agent_settings" in summary["applied"]


async def test_template_submit_respects_the_autopilot_daily_cap(wsa, meta):
    await set_plan(wsa, "pro")
    run_id = await _new_run(wsa, consent=False, website_url=None, answers={"prices": "x", "policy": "y"}, upload=None, industry="clinic")
    await _drive(wsa, run_id)
    await _clear_reviews(run_id)
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        tenant.settings = {**(tenant.settings or {}), "template_autopilot": {"day": NOW.date().isoformat(), "today": 10}}
        await db.commit()
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        summary = await golive.apply(db, tenant, Actor("user", None, "owner"), await db.get(OnboardingRun, uuid.UUID(run_id)), "all", now=NOW)
    assert any("daily template limit" in w for w in summary["waiting"])
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
    assert tenant.settings["template_autopilot"]["today"] == 10  # the cap was not exceeded
    async with await db_session() as db:
        from app.models.template import WhatsAppTemplate
        rows = (await db.execute(select(WhatsAppTemplate).where(WhatsAppTemplate.tenant_id == tenant.id))).scalars().all()
    assert rows and all(t.status == "draft" for t in rows)  # drafts stay drafts, nothing submitted


async def test_template_submits_count_toward_the_cap_when_room_is_left(wsa, meta):
    await set_plan(wsa, "pro")
    run_id = await _new_run(wsa, consent=False, website_url=None, answers={"prices": "x", "policy": "y"}, upload=None, industry="clinic")
    await _drive(wsa, run_id)
    await _clear_reviews(run_id)
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        summary = await golive.apply(db, tenant, Actor("user", None, "owner"), await db.get(OnboardingRun, uuid.UUID(run_id)), "all", now=NOW)
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
    assert tenant.settings["template_autopilot"]["today"] >= 1
    assert tenant.settings["template_autopilot"]["day"] == NOW.date().isoformat()


# ---- scheduler tick end to end -------------------------------------------------------------------------------------------------

async def test_one_scheduler_tick_advances_a_run_to_ready(wsa, monkeypatch):
    await set_plan(wsa, "pro")
    calls: list = []
    _fake_ai(monkeypatch, {"industry": "gym_fitness", "faq": {"services and prices": "Plans start at 999."}}, calls)
    run_id = await _new_run(wsa, consent=False, website_url=None, answers={}, upload=None, industry=None)
    seen = []
    for _ in range(6):
        await scheduler.tick()
        async with await db_session() as db:
            run = await db.get(OnboardingRun, uuid.UUID(run_id))
            seen.append((run.status, run.progress))
            if run.status == "ready":
                break
    assert run.status == "ready" and run.progress == 100
    assert seen[0][1] < 100  # it did not finish in one tick: one stage per tick
    assert len(calls) <= MAX_AI_CALLS_PER_RUN
    assert run.industry_suggested == "gym_fitness" and run.industry == "gym_fitness"


async def test_scheduler_skips_runs_for_plans_without_playbooks(wsa, monkeypatch):
    await set_plan(wsa, "pro")
    run_id = await _new_run(wsa, consent=False, website_url=None, answers={}, upload=None, industry="clinic")
    await set_plan(wsa, "starter")
    _fake_ai(monkeypatch, {})
    await scheduler.tick()
    async with await db_session() as db:
        run = await db.get(OnboardingRun, uuid.UUID(run_id))
    assert run.status == "queued" and run.progress == 0


# ---- PDF price lists -----------------------------------------------------------------------------------------------------------

def _pdf(pages: int = 1, encrypt: bool = False) -> bytes:
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=200, height=200)
    if encrypt:
        w.encrypt("secret")
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def test_pdf_limits_and_clear_messages():
    with pytest.raises(OnboardingError, match="2 MB"):
        inp.parse_price_upload("big.pdf", b"%PDF" + b"0" * 2_000_001)
    with pytest.raises(OnboardingError, match="10"):
        inp.parse_price_upload("long.pdf", _pdf(pages=11))
    with pytest.raises(OnboardingError, match="Password-protected"):
        inp.parse_price_upload("locked.pdf", _pdf(encrypt=True))
    with pytest.raises(OnboardingError, match="scanned"):
        inp.parse_price_upload("scan.pdf", _pdf(pages=1))  # blank page = no text layer
    with pytest.raises(OnboardingError, match="not a valid PDF"):
        inp.parse_price_upload("fake.pdf", b"hello world")


def test_pypdf_is_pinned_in_requirements():
    import pathlib
    req = pathlib.Path(__file__).resolve().parents[1] / "requirements.txt"
    assert "pypdf==7.4.2" in req.read_text(encoding="utf-8").replace("\r", "").split("\n")


# ---- scheduler isolation and industry list (found in browser QA) -----------------------------------------------------------

async def test_a_failing_scheduler_job_does_not_stop_onboarding(wsa, monkeypatch):
    """Found in browser QA: one job raising inside tick() skipped every job after it, including onboarding."""
    from app.services import payment_links
    await set_plan(wsa, "pro")
    run_id = await _new_run(wsa, consent=False, website_url=None, answers={}, upload=None, industry="clinic")

    async def boom(*_a, **_k):
        raise RuntimeError("simulated payment poll failure")
    monkeypatch.setattr(payment_links, "poll_open_links", boom)
    _fake_ai(monkeypatch, {})
    stats = await scheduler.tick()
    assert stats["payment_links"] == 0
    assert stats["onboarding_steps"] >= 1  # the step after the failing job still ran
    async with await db_session() as db:
        run = await db.get(OnboardingRun, uuid.UUID(run_id))
    assert run.progress > 0


async def test_industry_list_is_returned_while_a_run_is_in_progress(wsa):
    """Found in browser QA: the confirm-industry dropdown was empty once a run existed."""
    await set_plan(wsa, "pro")
    await _new_run(wsa, consent=False, website_url=None, answers={}, upload=None, industry=None)
    body = (await wsa.get("/onboarding/current")).json()
    assert body["run"] is not None
    assert len(body["industries"]) >= 8 and all("key" in i and "title" in i for i in body["industries"])
