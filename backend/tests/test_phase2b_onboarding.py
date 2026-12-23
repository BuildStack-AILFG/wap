"""Phase 2B smart onboarding: consent, masking, inputs, generation caps, review rules, go-live, idempotency, plan gates."""
from __future__ import annotations

import base64
import json
import re
import uuid
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import select

from app.models.automation_flow import AutomationFlow
from app.models.knowledge import KnowledgeSource
from app.models.onboarding import OnboardingItem, OnboardingRun
from app.models.segment import Segment
from app.models.tenant import Tenant
from app.services.ai import agent as ai_agent
from app.services.onboarding import MAX_AI_CALLS_PER_RUN, OnboardingError, generate, golive
from app.services.onboarding import inputs as inp
from app.services.tools.core import Actor
from tests.conftest import approved_template, db_session
from tests.test_plans_admin import set_plan
from tests.test_templates_broadcasts import _contacts, _sync

NOW = datetime(2026, 12, 18, 4, 30, tzinfo=timezone.utc)
PHONE_IN_TEXT = re.compile(r"\d{7,}")


@pytest.fixture(autouse=True)
def _clock(frozen_clock):
    yield


async def _tenant(ws) -> Tenant:
    async with await db_session() as db:
        return await db.get(Tenant, uuid.UUID(ws.tenant_id))


async def _new_run(ws, **kw) -> str:
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(ws.tenant_id))
        run = await generate.create_run(db, tenant, None, now=NOW, **kw)
        await db.commit()
        return str(run.id)


async def _drive(ws, run_id: str, http=None, max_stages: int = 10) -> None:
    for _ in range(max_stages):
        async with await db_session() as db:
            run = await db.get(OnboardingRun, uuid.UUID(run_id))
            if run.status == "ready":
                return
            await generate.run_stage(db, run, now=NOW, http=http)
    raise AssertionError("run did not finish")


def _mock_site(html: str = "<html><body><h1>Glow Salon</h1><p>We do haircuts.</p></body></html>", status: int = 200,
               ctype: str = "text/html; charset=utf-8", size: int | None = None, delay: float | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if delay:
            raise httpx.ReadTimeout("slow", request=request)
        body = html.encode() if size is None else b"x" * size
        return httpx.Response(status, headers={"content-type": ctype}, content=body)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ---- consent and masking --------------------------------------------------------------------------------------------------

async def test_without_consent_no_message_rows_are_read(wsa):
    await wsa.inbound("Do you do haircuts on Sunday?")
    async with await db_session() as db:
        class Spy:
            calls = 0

            async def execute(self, *a, **k):
                Spy.calls += 1
                raise AssertionError("messages must not be read without consent")
        lines = await inp.sample_messages(Spy(), uuid.UUID(wsa.tenant_id), consent=False, now=NOW)
    assert lines == [] and Spy.calls == 0


async def test_consent_is_stored_with_who_and_when(wsa):
    run_id = await _new_run(wsa, consent=True, website_url=None, answers={}, upload=None, industry="salon_spa")
    async with await db_session() as db:
        run = await db.get(OnboardingRun, uuid.UUID(run_id))
    assert run.consent_chat_history is True and run.consent_at is not None
    no_consent = await _new_run(wsa, consent=False, website_url=None, answers={}, upload=None, industry="salon_spa")
    async with await db_session() as db:
        run2 = await db.get(OnboardingRun, uuid.UUID(no_consent))
    assert run2.consent_chat_history is False and run2.consent_by is None


async def test_masking_removes_numbers_and_customer_names_from_the_ai_payload_and_items(wsa, monkeypatch):
    await wsa.inbound("Hi, this is Asha, my number is 919811112222, can I book a facial?", from_="919811112222", name="Asha")
    seen: list[str] = []

    async def fake_complete(key, *, system, messages, model=None, max_tokens=0, provider="anthropic"):
        seen.append(system + "\n" + "\n".join(m["content"] for m in messages))
        return json.dumps({"faq": {"services and prices": "We offer facials and haircuts."}, "industry": "salon_spa"})

    monkeypatch.setattr(ai_agent, "complete", fake_complete)
    monkeypatch.setattr(ai_agent, "connection", lambda tenant: ai_agent.AIConn(key="k", model="m", provider="anthropic", own=True))

    async def fake_meter(db, tenant, own):
        return None
    monkeypatch.setattr(ai_agent, "_meter", fake_meter)
    run_id = await _new_run(wsa, consent=True, website_url=None, answers={}, upload=None, industry=None)
    await _drive(wsa, run_id, http=None)
    payload = "\n".join(seen)
    assert "Asha" not in payload and "919811112222" not in payload
    assert PHONE_IN_TEXT.search(payload) is None
    async with await db_session() as db:
        items = (await db.execute(select(OnboardingItem).where(OnboardingItem.run_id == uuid.UUID(run_id)))).scalars().all()
    stored = json.dumps([i.payload for i in items]) + json.dumps([i.why for i in items])
    assert "Asha" not in stored and "919811112222" not in stored


def test_mask_text_handles_phones_emails_and_names():
    out = inp.mask_text("Ring +91 98765 43210 or a.b@mail.com; Priya booked", ["Priya"])
    assert "98765" not in out and "@mail" not in out and "Priya" not in out
    assert "[number]" in out and "[email]" in out and "[customer]" in out


# ---- website fetch and uploads ----------------------------------------------------------------------------------------------

def test_website_url_rules():
    assert inp.validate_url("example.com") == "https://example.com"
    for bad in ("ftp://x.com", "https://user:pw@x.com", "https://x.com/login"):
        with pytest.raises(OnboardingError):
            inp.validate_url(bad)


async def test_website_fetch_returns_text_and_strips_scripts():
    async with _mock_site("<html><script>var s=1</script><body><p>Open 10 to 8</p></body></html>") as http:
        text = await inp.fetch_website("https://glow.example", client=http)
    assert "Open 10 to 8" in text and "var s" not in text


async def test_website_fetch_rejects_non_html_large_and_error_pages():
    async with _mock_site(ctype="application/pdf") as http:
        with pytest.raises(OnboardingError, match="not an HTML"):
            await inp.fetch_website("https://glow.example", client=http)
    async with _mock_site(size=inp.FETCH_MAX_BYTES + 10) as http:
        with pytest.raises(OnboardingError, match="too large"):
            await inp.fetch_website("https://glow.example", client=http)
    async with _mock_site(status=500) as http:
        with pytest.raises(OnboardingError, match="error"):
            await inp.fetch_website("https://glow.example", client=http)


async def test_website_fetch_times_out_readably(monkeypatch):
    async with _mock_site(delay=1) as http:
        with pytest.raises(OnboardingError, match="too long"):
            await inp.fetch_website("https://glow.example", client=http)


async def test_website_fetch_refuses_cross_domain_redirect_and_password_pages():
    def redirect(request):
        return httpx.Response(302, headers={"location": "https://other.example/home"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(redirect)) as http:
        with pytest.raises(OnboardingError, match="another domain"):
            await inp.fetch_website("https://glow.example", client=http)
    async with _mock_site("<form><input type='password'></form>") as http:
        with pytest.raises(OnboardingError, match="password"):
            await inp.fetch_website("https://glow.example", client=http)


def test_upload_checks_csv_pdf_and_other_types():
    rows = inp.parse_price_upload("prices.csv", b"item,price\nHaircut,300\nFacial,800\n")
    assert rows == ["Haircut: 300", "Facial: 800"]
    with pytest.raises(OnboardingError, match="Only CSV or PDF"):
        inp.parse_price_upload("menu.docx", b"PK..")
    with pytest.raises(OnboardingError, match="not a valid PDF"):
        inp.parse_price_upload("list.pdf", b"not a pdf")
    with pytest.raises(OnboardingError, match="CSV instead"):
        inp.parse_price_upload("list.pdf", b"%PDF-1.4 ...")
    with pytest.raises(OnboardingError, match="200 KB"):
        inp.parse_price_upload("big.csv", b"a,b\n" + b"x" * 210_000)


# ---- generation: caps, resumable, review rules --------------------------------------------------------------------------------

async def test_generation_caps_ai_calls_and_resumes_after_a_restart(wsa, monkeypatch):
    calls = []

    async def fake_complete(key, **kw):
        calls.append(1)
        return json.dumps({"faq": {}, "industry": "clinic"})
    monkeypatch.setattr(ai_agent, "complete", fake_complete)
    monkeypatch.setattr(ai_agent, "connection", lambda tenant: ai_agent.AIConn(key="k", model="m", provider="anthropic", own=True))

    async def fake_meter(db, tenant, own):
        return None
    monkeypatch.setattr(ai_agent, "_meter", fake_meter)
    run_id = await _new_run(wsa, consent=False, website_url=None, answers={}, upload=None, industry=None)
    async with await db_session() as db:
        run = await db.get(OnboardingRun, uuid.UUID(run_id))
        await generate.run_stage(db, run, now=NOW)  # website (no URL: nothing fetched)
    async with await db_session() as db:  # a new session, as after a restart
        run = await db.get(OnboardingRun, uuid.UUID(run_id))
        assert run.inputs["stages_done"] == ["website"]
        assert await generate.run_stage(db, run, now=NOW) == "suggest"
    await _drive(wsa, run_id)
    async with await db_session() as db:
        run = await db.get(OnboardingRun, uuid.UUID(run_id))
    assert run.status == "ready" and run.ai_calls_used <= MAX_AI_CALLS_PER_RUN and len(calls) <= MAX_AI_CALLS_PER_RUN


async def test_price_and_policy_start_as_needs_review(wsa):
    await set_plan(wsa, "pro")
    run_id = await _new_run(wsa, consent=False, website_url=None, answers={"prices": "Haircut 300"}, upload=None, industry="salon_spa")
    await _drive(wsa, run_id)
    async with await db_session() as db:
        items = (await db.execute(select(OnboardingItem).where(OnboardingItem.run_id == uuid.UUID(run_id)))).scalars().all()
    for i in items:
        if i.type in {"price", "policy"}:
            assert i.status == "needs_review", i.type


async def test_go_live_is_blocked_while_price_or_policy_needs_review(wsa):
    await set_plan(wsa, "pro")
    run_id = await _new_run(wsa, consent=False, website_url=None, answers={}, upload=None, industry="salon_spa")
    await _drive(wsa, run_id)
    r = await wsa.post(f"/onboarding/runs/{run_id}/go-live", json={"scope": "all"})
    assert r.status_code == 422 and "Review" in r.json()["detail"]["error"]


async def test_agent_only_go_live_applies_just_the_agent_settings(wsa):
    await set_plan(wsa, "pro")
    run_id = await _new_run(wsa, consent=False, website_url=None, answers={}, upload=None, industry="gym_fitness")
    await _drive(wsa, run_id)
    r = await wsa.post(f"/onboarding/runs/{run_id}/go-live", json={"scope": "agent_only"})
    assert r.status_code == 200, r.text
    assert r.json()["applied"] == ["agent_settings"]
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        items = (await db.execute(select(OnboardingItem).where(OnboardingItem.run_id == uuid.UUID(run_id)))).scalars().all()
    assert tenant.settings["ai"]["tone"] == "energetic, encouraging and clear"
    assert {i.type for i in items if i.status == "applied"} == {"agent_settings"}


async def test_full_go_live_is_idempotent_and_campaign_waits_for_approval(wsa, meta, monkeypatch):
    await set_plan(wsa, "pro")
    await _sync(wsa, meta, approved_template("come_back_offer", body="Hi {{1}}, we miss you! Book a {{2}} this month and get {{3}} off.",
                                            category="MARKETING"))
    await _contacts(wsa, 3, prefix="91985000000")
    run_id = await _new_run(wsa, consent=False, website_url=None,
                            answers={"prices": "Haircut 300", "policy": "Refunds within 24 hours."}, upload=None, industry="salon_spa")
    await _drive(wsa, run_id)
    async with await db_session() as db:
        items = (await db.execute(select(OnboardingItem).where(OnboardingItem.run_id == uuid.UUID(run_id)))).scalars().all()
        for i in items:
            if i.type in {"price", "policy"}:
                i.status = "edited"
        await db.commit()
    first = await wsa.post(f"/onboarding/runs/{run_id}/go-live", json={"scope": "all"})
    assert first.status_code == 200, first.text
    second = await wsa.post(f"/onboarding/runs/{run_id}/go-live", json={"scope": "all"})
    assert second.status_code == 200, second.text
    async with await db_session() as db:
        tid = uuid.UUID(wsa.tenant_id)
        segs = (await db.execute(select(Segment).where(Segment.tenant_id == tid))).scalars().all()
        flows = (await db.execute(select(AutomationFlow).where(AutomationFlow.tenant_id == tid))).scalars().all()
        sources = (await db.execute(select(KnowledgeSource).where(KnowledgeSource.tenant_id == tid))).scalars().all()
    assert len({s.name for s in segs}) == len(segs) and len(segs) >= 1  # no duplicate segments after a second run
    assert len(flows) == len({f.name for f in flows})
    assert len(sources) >= 1 and len(sources) == len({s.title for s in sources})
    assert meta.sent == []  # go-live never sends to customers; the campaign only waits for approval
    assert first.json()["pending_approvals"] and not second.json()["applied"]


async def test_quota_marks_items_won_t_fit_instead_of_failing(wsa):
    await set_plan(wsa, "pro", quotas_override={"max_automation_flows": 0})
    run_id = await _new_run(wsa, consent=False, website_url=None, answers={"prices": "x", "policy": "y"}, upload=None, industry="restaurant_cloud_kitchen")
    await _drive(wsa, run_id)
    async with await db_session() as db:
        autos = (await db.execute(select(OnboardingItem).where(OnboardingItem.run_id == uuid.UUID(run_id), OnboardingItem.type == "automation"))).scalars().all()
    assert autos and all(a.status == "wont_fit" for a in autos)
    assert all("won't fit" in a.why.lower() for a in autos)


async def test_starter_and_growth_get_402_on_every_onboarding_route(wsa):
    for plan in ("starter", "growth"):
        await set_plan(wsa, plan)
        assert (await wsa.get("/onboarding/current")).status_code == 402, plan
        assert (await wsa.post("/onboarding/runs", json={"consent_chat_history": False})).status_code == 402, plan


async def test_pro_and_premium_get_200_on_onboarding_routes(wsa):
    for plan in ("pro", "premium"):
        await set_plan(wsa, plan)
        assert (await wsa.get("/onboarding/current")).status_code == 200, plan


async def test_one_setup_at_a_time_and_tenant_isolation(wsa, other):
    await set_plan(wsa, "pro")
    await set_plan(other, "pro")
    run_id = await _new_run(wsa, consent=False, website_url=None, answers={}, upload=None, industry="clinic")
    assert (await wsa.post("/onboarding/runs", json={})).status_code == 409
    assert (await other.post(f"/onboarding/runs/{run_id}/retry")).status_code == 404


async def test_edit_and_regenerate_an_item(wsa, monkeypatch):
    from tests.test_phase2c_part1 import _fake_ai  # Phase 2D (O5): FAQ rows come from AI drafts; the fake model drafts every topic
    from app.services.playbooks import faq_topic_names, get as _pb
    _fake_ai(monkeypatch, {"faq": {t: "Mon to Fri, 10am to 6pm." for t in faq_topic_names(_pb("clinic"))}})
    await set_plan(wsa, "pro")
    run_id = await _new_run(wsa, consent=False, website_url=None, answers={}, upload=None, industry="clinic")
    await _drive(wsa, run_id)
    cur = (await wsa.get("/onboarding/current")).json()["run"]
    faq = next(i for i in cur["items"] if i["type"] == "faq")
    r = await wsa.patch(f"/onboarding/items/{faq['id']}", json={"payload": {"answer": "Dr. Mehta is in on Mondays."}})
    assert r.status_code == 200 and r.json()["status"] == "edited" and r.json()["version"] == 2
    r2 = await wsa.post(f"/onboarding/items/{faq['id']}/regenerate")
    assert r2.status_code == 200 and r2.json()["version"] == 3
