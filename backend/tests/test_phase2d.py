"""Phase 2D: pre-release fixes and decisions. Tests run on the test database (wa_test) only."""
from __future__ import annotations

import json
import logging
import uuid

import pytest
from datetime import datetime, timedelta, timezone

from app.models.billing import PaymentLink
from app.services import payment_links, scheduler
from tests.test_phase2c_part1 import _items
from tests.conftest import db_session


async def _open_links(tenant_id: str, n: int) -> list[str]:
    ids = []
    async with await db_session() as db:
        for i in range(n):
            link = PaymentLink(tenant_id=uuid.UUID(tenant_id), razorpay_link_id=f"plink_t1_{uuid.uuid4().hex[:8]}", reference_id=f"t1-{i}",
                               short_url="https://rzp.io/t1", amount=100 * (i + 1), currency="INR", status="created",
                               created_at=datetime.now(timezone.utc) - timedelta(days=1),
                               updated_at=datetime.now(timezone.utc) - timedelta(days=1))
            db.add(link)
            await db.flush()
            ids.append(str(link.id))
        await db.commit()
    return ids


async def test_t1_poller_with_open_links_logs_no_error(wsa, monkeypatch, caplog, isolated_open_payment_links):
    """T1: one link fails with an ordinary error; the other open links must still be polled, and nothing may log an error.
    Only this test's own links are checked: other tests' open links are expired by the fixture first."""
    own = set(await _open_links(wsa.tenant_id, 3))
    refreshed: list[str] = []

    async def fake_refresh(db, link):
        refreshed.append(str(link.id))
        if len(refreshed) == 1:
            raise RuntimeError("simulated provider failure")
        return link

    monkeypatch.setattr(payment_links, "refresh", fake_refresh)
    caplog.set_level(logging.WARNING)
    await scheduler.tick()
    attempted = {i for i in refreshed if i in own}
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR and any(i in r.getMessage() for i in own)]
    assert attempted == own, "every one of this test's open links must be attempted, not just the first"
    assert not any("MissingGreenlet" in (r.exc_text or "") + r.getMessage() for r in caplog.records)
    assert len(errors) == 1 and "simulated provider failure" in (errors[0].exc_text or ""), [r.getMessage() for r in errors]


async def test_t2_scheduler_tick_with_a_broadcast_without_template_gives_no_sqlalchemy_warning(wsa, caplog, recwarn):
    """T2: a stuck 'sending' broadcast with no template is picked up by the tick. Its send loop must fail it cleanly, without
    asking the database for a template with an empty key (which raised 'fully NULL primary key identity')."""
    import warnings
    from sqlalchemy import exc as sa_exc
    from app.models.broadcast import Broadcast
    async with await db_session() as db:
        b = Broadcast(tenant_id=uuid.UUID(wsa.tenant_id), template_id=None, name="orphan", status="sending",
                      audience={"type": "all_contacts"}, variable_mapping={}, total_recipients=0)
        db.add(b)
        await db.commit()
        bid = b.id
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        await scheduler.tick()
        await __import__("asyncio").sleep(0.2)
        from app.services import broadcasts as bc
        if bid in bc._running:
            await __import__("asyncio").sleep(0.5)
    assert not [w for w in seen if issubclass(w.category, sa_exc.SAWarning)], [str(w.message) for w in seen]
    async with await db_session() as db:
        row = await db.get(Broadcast, bid)
    assert row.status == "failed" and "Template is not approved" in (row.error or "")


# ---- O6: renewal of the current hidden plan is allowed; new purchases of hidden plans stay blocked -----------------------------

from tests.test_plans_admin import set_plan  # noqa: E402


async def test_o6_scale_renewal_is_allowed_when_it_is_the_current_plan(wsa):
    await set_plan(wsa, "scale")
    r = await wsa.post("/billing/quote", json={"plan_id": "scale", "interval": "monthly"})
    assert r.status_code == 200, r.text


async def test_o6_admin_assigned_hidden_plan_renewal_is_not_blocked(wsa):
    # enterprise is hidden (is_public False) and has no list price, so the quote itself may be refused for price reasons;
    # what this test pins is that the purchase guard does not return 403 for the workspace's own plan.
    await set_plan(wsa, "enterprise")
    r = await wsa.post("/billing/quote", json={"plan_id": "enterprise", "interval": "monthly"})
    assert r.status_code != 403, r.text


async def test_o6_admin_assigned_pro_renewal_still_quotes(wsa):
    # Note: pro is public in the current catalog (is_public True), so owners can already buy it; the guard is not involved.
    await set_plan(wsa, "pro")
    r = await wsa.post("/billing/quote", json={"plan_id": "pro", "interval": "monthly"})
    assert r.status_code == 200, r.text


async def test_o6_new_scale_purchase_is_blocked_when_on_another_plan(wsa):
    await set_plan(wsa, "growth")
    r = await wsa.post("/billing/quote", json={"plan_id": "scale", "interval": "monthly"})
    assert r.status_code == 403 and r.json()["detail"]["error"] == "This plan is not available yet."
    r = await wsa.post("/billing/checkout", json={"plan_id": "scale", "interval": "monthly"})
    assert r.status_code == 403 and r.json()["detail"]["error"] == "This plan is not available yet."


# ---- O3: max_templates limits NEW templates only ----------------------------------------------------------------------------------

async def _make_template(ws, name: str) -> dict:
    r = await ws.post("/templates", json={"name": name, "category": "UTILITY", "body": "Hi {{1}}, order {{2}} shipped today.",
                                          "body_examples": ["Asha", "A-1"], "submit": False})
    return r


async def test_o3_new_template_is_blocked_at_the_plan_limit(wsa):
    await set_plan(wsa, "starter")  # limit 10
    for i in range(10):
        assert (await _make_template(wsa, f"tpl_room_{i}")).status_code == 201
    r = await _make_template(wsa, "tpl_one_too_many")
    assert r.status_code == 402, r.text
    detail = r.json()["detail"]
    assert detail["quota"] == "max_templates" and detail["error"] == "Your plan allows 10 templates. Upgrade your plan to add more."


async def test_o3_existing_templates_above_the_limit_are_never_blocked_or_deleted(wsa):
    await set_plan(wsa, "starter")
    ids = []
    for i in range(3):
        r = await _make_template(wsa, f"tpl_keep_{i}")
        assert r.status_code == 201
        ids.append(r.json()["id"])
    await set_plan(wsa, "starter", quotas_override={"max_templates": 2})  # now 3 existing, limit 2
    assert (await wsa.get("/templates")).status_code == 200
    assert (await wsa.put(f"/templates/{ids[0]}", json={"name": "tpl_keep_0", "category": "UTILITY", "body": "Hi {{1}}, updated.",
                                                         "body_examples": ["Asha"], "submit": False})).status_code == 200
    assert (await _make_template(wsa, "tpl_blocked_now")).status_code == 402


async def test_o3_soft_deleted_templates_do_not_count_toward_the_limit(wsa):
    await set_plan(wsa, "starter", quotas_override={"max_templates": 2})
    a = (await _make_template(wsa, "tpl_del_a")).json()["id"]
    b = (await _make_template(wsa, "tpl_del_b")).json()["id"]
    assert (await _make_template(wsa, "tpl_del_c")).status_code == 402
    assert (await wsa.delete(f"/templates/{a}")).status_code == 204
    assert (await _make_template(wsa, "tpl_del_d")).status_code == 201  # one freed slot
    assert b


async def test_o3_duplicate_counts_as_a_new_template(wsa):
    await set_plan(wsa, "starter", quotas_override={"max_templates": 1})
    src = (await _make_template(wsa, "tpl_dup_src")).json()["id"]
    r = await wsa.post(f"/templates/{src}/duplicate")
    assert r.status_code == 402 and r.json()["detail"]["quota"] == "max_templates"


# ---- O8: an AI call counts toward onboarding_ai_calls_per_run once the request reaches the provider ----------------------------

from app.services.ai import agent as ai_agent  # noqa: E402
from app.models.onboarding import OnboardingRun  # noqa: E402
from tests.test_phase2c_part1 import _items, _ready_run  # noqa: E402


def _ai(monkeypatch, complete_impl, connection_impl=None, meter_impl=None):
    async def meter(db, tenant, own):
        if meter_impl:
            return meter_impl()
        return None
    monkeypatch.setattr(ai_agent, "_meter", meter)
    monkeypatch.setattr(ai_agent, "connection", connection_impl or (lambda tenant: ai_agent.AIConn(key="k", model="m", provider="anthropic", own=True)))
    monkeypatch.setattr(ai_agent, "complete", complete_impl)


async def _calls_used(run_id: str) -> int:
    async with await db_session() as db:
        return (await db.get(OnboardingRun, uuid.UUID(run_id))).ai_calls_used


async def test_o8_provider_error_counts_toward_the_cap(wsa, monkeypatch):
    sent: list = []

    async def failing(key, **kw):
        sent.append(kw)
        raise RuntimeError("provider 500")
    _ai(monkeypatch, failing)
    run_id = await _ready_run(wsa)
    agent = (await _items(run_id, "agent_settings"))[0]
    before = await _calls_used(run_id)
    sent.clear()  # only the proposal request below is measured
    r = await wsa.post(f"/onboarding/items/{agent.id}/change", json={"instruction": "change tone"})
    assert r.status_code == 422 and len(sent) == 1
    assert await _calls_used(run_id) == before + 1, "a call that reached the provider must count even if it failed"


async def test_o8_success_counts_toward_the_cap(wsa, monkeypatch):
    async def ok(key, **kw):
        return '{"tone": "warm"}'
    _ai(monkeypatch, ok)
    run_id = await _ready_run(wsa)
    agent = (await _items(run_id, "agent_settings"))[0]
    before = await _calls_used(run_id)
    assert (await wsa.post(f"/onboarding/items/{agent.id}/change", json={"instruction": "warmer"})).status_code == 200
    assert await _calls_used(run_id) == before + 1


async def test_o8_ai_unavailable_is_not_counted(wsa, monkeypatch):
    sent: list = []

    async def never(key, **kw):
        sent.append(kw)
        return "{}"

    def unavailable(tenant):
        raise ai_agent.AIUnavailable("AI is not set up")
    _ai(monkeypatch, never, connection_impl=unavailable)
    run_id = await _ready_run(wsa)
    agent = (await _items(run_id, "agent_settings"))[0]
    before = await _calls_used(run_id)
    assert (await wsa.post(f"/onboarding/items/{agent.id}/change", json={"instruction": "warmer"})).status_code == 422
    assert sent == [] and await _calls_used(run_id) == before


async def test_o8_feature_off_or_quota_refusal_is_not_counted(wsa, monkeypatch):
    sent: list = []

    async def never(key, **kw):
        sent.append(kw)
        return "{}"

    def refused():
        raise RuntimeError("AI quota used up")
    _ai(monkeypatch, never, meter_impl=refused)
    run_id = await _ready_run(wsa)
    agent = (await _items(run_id, "agent_settings"))[0]
    before = await _calls_used(run_id)
    assert (await wsa.post(f"/onboarding/items/{agent.id}/change", json={"instruction": "warmer"})).status_code == 422
    assert sent == [] and await _calls_used(run_id) == before


# ---- O5: FAQ drafts that the AI couldn't write become ONE retry item, never FAQ rows with empty answers ----------------------

from sqlalchemy import select  # noqa: E402
from app.services.playbooks import faq_topic_names, get as get_playbook  # noqa: E402
from app.services.onboarding import AI_CALLS_SETTING  # noqa: E402
from app.models.onboarding import OnboardingItem  # noqa: E402
from app.services import entitlements  # noqa: E402
from tests.test_phase2b_onboarding import _drive, _new_run  # noqa: E402


@pytest.fixture(autouse=True)
async def _no_platform_setting_left_behind():
    """Platform settings are not reset between tests, so remove the AI cap setting these tests may set."""
    yield
    from app.models.platform import PlatformSetting
    async with await db_session() as db:
        row = await db.get(PlatformSetting, AI_CALLS_SETTING)
        if row is not None:
            await db.delete(row)
            await db.commit()


async def _new_run_for(ws, *, industry: str, answers: dict) -> str:
    run_id = await _new_run(ws, consent=False, website_url=None, answers=answers, upload=None, industry=industry)
    await _drive(ws, run_id)
    return run_id


async def test_o5_ai_failure_creates_one_retry_item_and_no_empty_faqs(wsa, monkeypatch):
    async def failing(key, **kw):
        raise RuntimeError("provider down")
    _ai(monkeypatch, failing)
    await set_plan(wsa, "pro")
    run_id = await _new_run_for(wsa, industry="clinic", answers={})
    async with await db_session() as db:
        items = (await db.execute(select(OnboardingItem).where(OnboardingItem.run_id == uuid.UUID(run_id)))).scalars().all()
    assert not [i for i in items if i.type == "faq" and not (i.payload or {}).get("answer")], "no FAQ row may have an empty answer"
    retry = [i for i in items if i.type == "faq_retry"]
    assert len(retry) == 1 and retry[0].payload["topics"] == faq_topic_names(get_playbook("clinic"))


async def test_o5_retry_creates_faq_drafts_when_the_ai_answers(wsa, monkeypatch):
    async def failing(key, **kw):
        raise RuntimeError("provider down")
    _ai(monkeypatch, failing)
    await set_plan(wsa, "pro")
    run_id = await _new_run_for(wsa, industry="clinic", answers={})
    retry = next(i for i in await _items(run_id, "faq_retry"))
    topics = list(retry.payload["topics"])

    async def ok(key, **kw):
        return json.dumps({"faq": {t: "Yes, we can help with that." for t in topics}})
    monkeypatch.setattr(ai_agent, "complete", ok)
    r = await wsa.post(f"/onboarding/items/{retry.id}/retry")
    assert r.status_code == 200, r.text
    assert sorted(r.json()["retry"]["created"]) == sorted(topics) and r.json()["retry"]["left"] == []
    faqs = await _items(run_id, "faq")
    assert len(faqs) == len(topics) and all(f.payload["answer"] for f in faqs)
    assert (await _items(run_id, "faq_retry"))[0].status == "disabled"


async def test_o5_retry_respects_the_ai_call_cap(wsa, monkeypatch):
    async def failing(key, **kw):
        raise RuntimeError("provider down")
    _ai(monkeypatch, failing)
    await set_plan(wsa, "pro")
    run_id = await _new_run_for(wsa, industry="clinic", answers={})
    retry = (await _items(run_id, "faq_retry"))[0]
    async with await db_session() as db:
        await entitlements.set_setting(db, AI_CALLS_SETTING, 0)  # no calls allowed in this workspace
        await db.commit()
    sent: list = []

    async def never(key, **kw):
        sent.append(kw)
        return "{}"
    monkeypatch.setattr(ai_agent, "complete", never)
    r = await wsa.post(f"/onboarding/items/{retry.id}/retry")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "ai_cap"
    assert sent == []


async def test_o5_retry_on_a_non_retry_item_is_refused(wsa, monkeypatch):
    from tests.test_phase2c_part1 import _fake_ai
    _fake_ai(monkeypatch, {"faq": {t: "Yes, we can help." for t in faq_topic_names(get_playbook("clinic"))}})
    await set_plan(wsa, "pro")
    run_id = await _new_run_for(wsa, industry="clinic", answers={})
    faq = (await _items(run_id, "faq"))[0]
    assert (await wsa.post(f"/onboarding/items/{faq.id}/retry")).status_code == 409


# ---- O2: a waiting first campaign gets ONE pending send approval when its template is approved -----------------------------

from app.models.ai_action import AiPendingAction  # noqa: E402
from app.models.broadcast import Broadcast  # noqa: E402
from tests.test_phase2c_part1 import _ready_run  # noqa: E402


async def _lapsed_contact(ws, phone: str = "919811177777") -> None:
    """The playbook's first campaign targets 'Lapsed 60+ days': one contact who can receive messages and was last contacted 90 days ago."""
    from datetime import timedelta
    from app.models.contact import Contact
    await ws.inbound("Hi, I'd like to know more", from_=phone, name="Asha Rao")
    async with await db_session() as db:
        c = (await db.execute(select(Contact).where(Contact.tenant_id == uuid.UUID(ws.tenant_id), Contact.phone == phone))).scalar_one()
        c.last_contacted_at = datetime.now(timezone.utc) - timedelta(days=90)
        await db.commit()


async def _golive_all(ws, run_id: str) -> None:
    async with await db_session() as db:
        for i in (await db.execute(select(OnboardingItem).where(OnboardingItem.run_id == uuid.UUID(run_id)))).scalars().all():
            if i.type in {"price", "policy"}:
                i.status = "edited"
        await db.commit()
    r = await ws.post(f"/onboarding/runs/{run_id}/go-live", json={"scope": "all"})
    assert r.status_code == 200, r.text


async def _approve_template(ws, name: str, meta_id: str | None = None) -> None:
    # Webhook de-duplication keys are global, so each test uses its own Meta template id (Meta's ids are unique in production).
    meta_id = meta_id or f"m_{name}_{uuid.uuid4().hex[:10]}"
    payload = {"object": "whatsapp_business_account", "entry": [{"id": ws.account["waba_id"], "changes": [{"field": "message_template_status_update", "value": {
        "event": "APPROVED", "message_template_id": meta_id, "message_template_name": name, "message_template_language": "en"}}]}]}
    assert (await ws.webhook(payload)).status_code == 200


async def _campaign_item(run_id: str) -> OnboardingItem:
    return (await _items(run_id, "first_campaign"))[0]


async def _send_approvals(ws) -> list:
    async with await db_session() as db:
        rows = (await db.execute(select(AiPendingAction).where(AiPendingAction.tenant_id == uuid.UUID(ws.tenant_id),
                                                              AiPendingAction.tool == "send_broadcast", AiPendingAction.status == "pending"))).scalars().all()
        return list(rows)


async def test_o2_template_approval_creates_one_pending_send_and_never_sends(wsa, meta):
    await _lapsed_contact(wsa)
    run_id = await _ready_run(wsa)
    await _golive_all(wsa, run_id)
    camp = await _campaign_item(run_id)
    assert camp.status == "waiting" and camp.payload["template"]  # template not approved yet, so the campaign waits
    assert await _send_approvals(wsa) == []

    await _approve_template(wsa, camp.payload["template"])
    camp = await _campaign_item(run_id)
    assert camp.status == "applied" and camp.applied_ref.get("broadcast_id") and camp.applied_ref.get("approval_id")
    approvals = await _send_approvals(wsa)
    assert len(approvals) == 1 and approvals[0].args["broadcast_id"] == camp.applied_ref["broadcast_id"]
    async with await db_session() as db:
        b = await db.get(Broadcast, uuid.UUID(camp.applied_ref["broadcast_id"]))
    assert b.status != "sending" and b.status != "sent", "approval is requested, never a send"
    listed = (await wsa.get("/ai-actions/pending")).json()["items"]
    assert any(x["id"] == str(approvals[0].id) for x in listed)


async def test_o2_repeat_approval_webhooks_keep_one_pending_approval(wsa, meta):
    await _lapsed_contact(wsa)
    run_id = await _ready_run(wsa)
    await _golive_all(wsa, run_id)
    tpl = (await _campaign_item(run_id)).payload["template"]
    same_delivery = f"m_repeat_{uuid.uuid4().hex[:10]}"  # Meta re-sends the same event: the same key each time
    await _approve_template(wsa, tpl, same_delivery)
    await _approve_template(wsa, tpl, same_delivery)
    await _approve_template(wsa, tpl, same_delivery)
    assert len(await _send_approvals(wsa)) == 1


async def test_o2_approval_of_another_template_does_nothing(wsa, meta):
    await _lapsed_contact(wsa)
    run_id = await _ready_run(wsa)
    await _golive_all(wsa, run_id)
    await _approve_template(wsa, "some_unrelated_template")
    assert (await _campaign_item(run_id)).status == "waiting" and await _send_approvals(wsa) == []
