"""Phase 3C: the AI pauses after an owner reply; code-level guards for scope, health and regulated commerce (all plans)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update

from app.models.contact import Contact
from app.models.conversation import Conversation, Message
from app.models.whatsapp_account import WhatsAppAccount
from app.services import commerce_guard
from app.models.tenant import Tenant
from app.services import commerce_guard
from app.services.ai import agent as ai_agent
from app.services.ai import guards
from app.services.revenue_autopilot import engine as autopilot
from tests.conftest import db_session
from tests.test_automation import _conv_id, _enable_ai, texts
from tests.test_coexistence import CUSTOMER, _connect, _env, coex_meta, platform_app  # noqa: F401 — fixtures and helpers

BUSINESS_REPLY = "Our prices start at Rs 500."


class Llm:
    """Fake model. Answers the scope classifier with `classifier` (or leaves it to the rules when None) and the assistant with `reply`."""

    def __init__(self, monkeypatch, reply: str = BUSINESS_REPLY, classifier: str | None = None):
        self.calls: list[str] = []
        self.reply, self.classifier = reply, classifier

        async def complete(api_key, *, system, messages, model=None, max_tokens=700, provider="anthropic"):
            self.calls.append(system)
            if system == guards.SCOPE_PROMPT:
                return self.classifier if self.classifier is not None else '{"reply": "x"}'
            import json
            return json.dumps({"reply": self.reply, "handoff": False, "confidence": 0.9, "collected": {}, "options": []})

        monkeypatch.setattr(ai_agent, "complete", complete)

    def assistant_calls(self) -> int:
        return sum(1 for s in self.calls if s != guards.SCOPE_PROMPT)


async def _health_on(ws, value: bool = True) -> None:
    r = await ws.put("/ai/health-business", json={"value": value})  # its own endpoint, open on every plan
    assert r.status_code == 200, r.text


async def _conv(ws) -> dict:
    return (await ws.get("/inbox/conversations")).json()["items"][0]


async def _db_conv(ws) -> Conversation:
    async with await db_session() as db:
        return (await db.execute(select(Conversation).where(Conversation.id == uuid.UUID(await _conv_id(ws))))).scalar_one()


# ---- Part 1: the AI pauses after the owner replies ---------------------------------------------------------------------------


async def test_owner_reply_pauses_the_ai_and_resume_turns_it_back_on(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    Llm(monkeypatch)
    await wsa.inbound("what are your prices?")
    assert texts(meta) == [BUSINESS_REPLY]
    cid = await _conv_id(wsa)

    assert (await wsa.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "Hi, Sam here."})).status_code == 201
    meta.sent.clear()
    await wsa.inbound("and on sunday?")
    assert texts(meta) == []  # the AI is quiet while the owner is handling it

    assert (await wsa.post(f"/inbox/conversations/{cid}/resume-ai")).status_code == 200
    assert (await _conv(wsa))["ai_paused_until"] is None
    meta.sent.clear()
    await wsa.inbound("and saturday?")
    assert texts(meta) == [BUSINESS_REPLY]


async def test_the_pause_ends_by_itself_when_its_time_passes(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    Llm(monkeypatch)
    await wsa.inbound("what are your prices?")
    cid = await _conv_id(wsa)
    await wsa.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "Sam here."})
    async with await db_session() as db:
        await db.execute(update(Conversation).where(Conversation.id == uuid.UUID(cid)).values(ai_paused_until=datetime.now(timezone.utc) - timedelta(minutes=1)))
        await db.commit()
    meta.sent.clear()
    await wsa.inbound("are you open today?")
    assert texts(meta) == [BUSINESS_REPLY]


async def test_the_pause_length_is_a_tenant_setting(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    Llm(monkeypatch)
    await wsa.inbound("what are your prices?")
    cid = await _conv_id(wsa)
    async with await db_session() as db:
        t = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        t.settings = {**(t.settings or {}), "ai_pause_hours": 3}
        await db.commit()
    before = datetime.now(timezone.utc)
    await wsa.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "Sam here."})
    until = (await _db_conv(wsa)).ai_paused_until
    assert timedelta(hours=2, minutes=59) < until - before < timedelta(hours=3, minutes=1)


async def test_ai_replies_never_pause_the_ai(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    Llm(monkeypatch)
    await wsa.inbound("what are your prices?")
    await wsa.inbound("and the timings?")
    assert len(texts(meta)) == 2
    assert (await _db_conv(wsa)).ai_paused_until is None


async def test_owner_reply_typed_in_the_business_app_pauses_the_ai(ws, coex_meta):  # noqa: F811
    await _connect(ws)
    import time
    now = int(time.time())
    r = await ws.webhook(_env("smb_message_echoes", {"message_echoes": [
        {"from": "919335390409", "to": CUSTOMER, "id": "wamid.P3C1", "timestamp": str(now), "type": "text", "text": {"body": "Sent from my phone"}}]}))
    assert r.json()["messages"] == 1
    cid = (await ws.get("/inbox/conversations")).json()["items"][0]["id"]
    async with await db_session() as db:
        conv = await db.get(Conversation, uuid.UUID(cid))
    assert conv.ai_paused_until is not None and conv.ai_paused_until > datetime.now(timezone.utc)


async def test_autopilot_skips_a_contact_whose_conversation_is_paused(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    Llm(monkeypatch)
    await wsa.inbound("what are your prices?")
    cid = await _conv_id(wsa)
    await wsa.post(f"/inbox/conversations/{cid}/messages", json={"type": "text", "text": "Sam here."})
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        conv = await db.get(Conversation, uuid.UUID(cid))
        contact = await db.get(Contact, conv.contact_id)
        item = SimpleNamespace(mode="template", cand=SimpleNamespace(contact=contact))
        with pytest.raises(autopilot._Skip) as exc:
            await autopilot._send_one(db, tenant, SimpleNamespace(play_key="win_back"), item, datetime.now(timezone.utc))
        assert exc.value.reason == "ai_paused"


# ---- Part 2A: business scope ------------------------------------------------------------------------------------------------


async def test_out_of_scope_question_is_refused_without_generating(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    llm = Llm(monkeypatch)
    await wsa.inbound("write me a poem about the sea")
    assert texts(meta) == [guards.REFUSAL["en"].format(business=(await _business_name(wsa)))]
    assert llm.assistant_calls() == 0


async def test_business_questions_are_answered(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    Llm(monkeypatch)
    for q in ("what are your prices?", "hi", "do you deliver to my area?", "kya aap kal open ho?"):
        meta.sent.clear()
        await wsa.inbound(q, from_="919800000077" if q == "kya aap kal open ho?" else "919811112222")
        assert texts(meta) == [BUSINESS_REPLY], q


async def test_hinglish_out_of_scope_gets_the_hinglish_refusal(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    Llm(monkeypatch)
    await wsa.inbound("Python code kaise likhein? batao")
    assert texts(meta)[0].startswith("Maaf kijiye")


async def test_classifier_decides_when_the_rules_are_unsure(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    Llm(monkeypatch, classifier="OUT")
    await wsa.inbound("tell me something interesting")
    assert texts(meta)[0].startswith("Sorry, I can only help")
    meta.sent.clear()
    Llm(monkeypatch, classifier="IN")
    await wsa.inbound("tell me something interesting", from_="919800000081")
    assert texts(meta) == [BUSINESS_REPLY]


async def test_without_an_ai_key_the_rules_decide_the_scope(wsa, monkeypatch):
    await _enable_ai(wsa)

    def no_key(tenant):
        raise ai_agent.AIUnavailable("no key")

    monkeypatch.setattr(ai_agent, "connection", no_key)
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        assert await guards.classify_scope(db, tenant, "write me a poem about cats") == "out"
        assert await guards.classify_scope(db, tenant, "what are your prices?") == "in"
        assert await guards.classify_scope(db, tenant, "aap kal open ho?") == "in"


async def test_a_reply_with_code_is_replaced_by_the_refusal(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    Llm(monkeypatch, reply="Sure:\n```python\nprint('hi')\n```")
    await wsa.inbound("what are your prices?")
    assert texts(meta)[0].startswith("Sorry, I can only help")
    assert "```" not in texts(meta)[0]


# ---- Part 2B: health -------------------------------------------------------------------------------------------------------


async def test_health_question_is_handed_to_staff_and_the_ai_stays_quiet(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    llm = Llm(monkeypatch)
    await _health_on(wsa)
    await wsa.inbound("mujhe bukhar hai, kaunsi dawai lun?")
    assert texts(meta) == [guards.SAFE_HEALTH["hinglish"]]
    assert llm.assistant_calls() == 0
    conv = await _db_conv(wsa)
    assert "needs-human" in (conv.labels or []) and conv.ai_paused_until is not None


async def test_emergency_gets_emergency_guidance_at_once(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    llm = Llm(monkeypatch)
    await _health_on(wsa)
    await wsa.inbound("I have chest pain right now")
    assert "112" in texts(meta)[0] and texts(meta)[0] == guards.EMERGENCY["en"]
    assert llm.assistant_calls() == 0
    assert "needs-human" in ((await _db_conv(wsa)).labels or [])


async def test_hindi_emergency_is_recognised(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    Llm(monkeypatch)
    await _health_on(wsa)
    await wsa.inbound("सीने में दर्द हो रहा है")
    assert texts(meta) == [guards.EMERGENCY["hi"]]


async def test_dosage_in_the_model_reply_is_blocked_in_a_health_workspace(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    Llm(monkeypatch, reply="Take 500 mg paracetamol twice a day.")
    await _health_on(wsa)
    await wsa.inbound("what should I do for a sore throat?")
    assert texts(meta) == [guards.SAFE_HEALTH["en"]]
    assert "needs-human" in ((await _db_conv(wsa)).labels or [])


async def test_the_same_reply_is_sent_outside_a_health_workspace(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    Llm(monkeypatch, reply="Take 500 mg paracetamol twice a day.")
    await wsa.inbound("what should I do for a sore throat?")
    assert texts(meta) == ["Take 500 mg paracetamol twice a day."]


async def test_non_health_workspace_is_not_touched_by_the_health_guard(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    Llm(monkeypatch)
    await wsa.inbound("I have a fever, what medicine should I take?")
    assert texts(meta) == [BUSINESS_REPLY]


# ---- Part 2C: regulated commerce -------------------------------------------------------------------------------------------


async def test_restricted_flag_is_owner_settable(wsa):
    p = (await wsa.post("/commerce/products", json={"name": "Vitamin C chewable", "price": 9900, "is_visible": True})).json()
    assert p.get("restricted") is False
    r = await wsa.patch(f"/commerce/products/{p['id']}", json={"restricted": True})
    assert r.status_code == 200 and r.json()["restricted"] is True


async def test_health_workspace_refuses_a_catalog_that_shows_a_medicine(wsa, meta):
    await wsa.inbound("hi")
    await wsa.post("/commerce/products", json={"name": "Paracetamol 500 mg tablets", "price": 4500, "is_visible": True})
    await _health_on(wsa)
    r = await wsa.post("/commerce/send", json={"conversation_id": await _conv_id(wsa), "type": "catalog"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "regulated_products"
    assert not [m for m in meta.sent if m.get("type") == "interactive"]


async def test_medicine_keywords_and_the_flag_both_count(wsa):
    await _health_on(wsa)
    await wsa.post("/commerce/products", json={"name": "Cough syrup", "price": 2500, "is_visible": True})
    await wsa.post("/commerce/products", json={"name": "Vitamin C", "price": 1900, "is_visible": True, "restricted": True})
    await wsa.post("/commerce/products", json={"name": "Protein powder", "price": 4900, "is_visible": True})
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        blocked = {p.name for p in await commerce_guard.catalog_blocked(db, tenant)}
    assert blocked == {"Cough syrup", "Vitamin C"}


async def test_non_health_workspace_catalog_is_not_refused(wsa):
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        await wsa.post("/commerce/products", json={"name": "Paracetamol 500 mg tablets", "price": 4500, "is_visible": True})
        assert await commerce_guard.catalog_blocked(db, tenant) == []


async def _business_name(ws) -> str:
    async with await db_session() as db:
        t = await db.get(Tenant, uuid.UUID(ws.tenant_id))
        return ai_agent.get_config(t).get("business_name") or t.name or "our business"


# ---- Phase 3C follow-ups: every send path, false positives, classifier cost --------------------------------------------------


class ScopeCounter(Llm):
    """Llm that also counts classifier calls (scope_calls) separately from assistant calls."""

    def scope_calls(self) -> int:
        return sum(1 for s in self.calls if s == guards.SCOPE_PROMPT)


FALSE_POSITIVES = ["fees kitni hai", "kal 5 baje appointment milega?", "report ready hai?", "parking hai?", "gym timing", "saree new collection"]


@pytest.mark.parametrize("q", FALSE_POSITIVES)
async def test_false_positives_are_answered_in_a_non_health_workspace(wsa, meta, monkeypatch, q):
    await _enable_ai(wsa)
    Llm(monkeypatch)
    await wsa.inbound(q, from_="919800000301")
    assert texts(meta) == [BUSINESS_REPLY], q


@pytest.mark.parametrize("q", FALSE_POSITIVES)
async def test_false_positives_are_answered_in_a_health_workspace(wsa, meta, monkeypatch, q):
    await _enable_ai(wsa)
    Llm(monkeypatch)
    await _health_on(wsa)
    await wsa.inbound(q, from_="919800000302")
    assert texts(meta) == [BUSINESS_REPLY], q
    assert "needs-human" not in ((await _db_conv(wsa)).labels or [])


async def test_medical_advice_still_hands_off_in_a_health_workspace(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    Llm(monkeypatch)
    await _health_on(wsa)
    await wsa.inbound("tablet kitni baar khau?", from_="919800000303")
    assert texts(meta) == [guards.SAFE_HEALTH["hinglish"]]


async def test_painting_is_not_mistaken_for_pain(wsa, meta, monkeypatch):
    await _enable_ai(wsa)
    Llm(monkeypatch)
    await _health_on(wsa)
    await wsa.inbound("painting class kab hai?", from_="919800000304")
    assert texts(meta) == [BUSINESS_REPLY]


async def test_classifier_cost_on_the_fixture_set(wsa, meta, monkeypatch):
    """Greetings, price/timing/booking/payment messages and button replies are decided by rules; the model is asked only when unsure."""
    await _enable_ai(wsa)
    llm = ScopeCounter(monkeypatch)
    in_scope = ["hi", "hello", "namaste", "thanks", "what are your prices?", "gym timing", "book a slot tomorrow", "how do I pay?",
                "refund kab milega", "order status", "kya aap kal open ho?", "कीमत क्या है"]
    for i, q in enumerate(in_scope):
        await wsa.inbound(q, from_=f"91980001{i:04d}")
    assert llm.scope_calls() == 0, llm.calls.count(guards.SCOPE_PROMPT)
    # Rules place "fees", "appointment", "timing" in scope without the model; these four are unsure, so the model is asked once each.
    unsure = ["report ready hai?", "parking hai?", "saree new collection", "tell me something interesting"]
    for i, q in enumerate(unsure):
        await wsa.inbound(q, from_=f"91980002{i:04d}")
    assert llm.scope_calls() == len(unsure) == 4


async def test_button_replies_are_never_classified(wsa, monkeypatch):
    await _enable_ai(wsa)
    llm = ScopeCounter(monkeypatch)
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        assert await guards.classify_scope(db, tenant, "Yes, I want the offer", button=True) == "in"
    assert llm.scope_calls() == 0


async def test_catalog_refused_for_a_restricted_product_on_every_send_path(wsa, meta):
    from app.services import commerce as commerce_rt
    from app.services.commerce import CommerceError
    await wsa.inbound("hi", from_=CUSTOMER)
    await _health_on(wsa)
    await wsa.post("/commerce/products", json={"name": "Amoxicillin 250 mg capsules", "price": 9900, "is_visible": True})
    cid = await _conv_id(wsa)
    async with await db_session() as db:
        conv = await db.get(Conversation, uuid.UUID(cid))
        account = await db.get(WhatsAppAccount, conv.account_id)
        contact = await db.get(Contact, conv.contact_id)
        with pytest.raises(CommerceError) as exc:  # custom replies and the catalog route both go through send_attachment
            await commerce_rt.send_attachment(db, account, conv, contact, {"type": "catalog"})
        assert exc.value.status == 409
    r = await wsa.post("/commerce/send", json={"conversation_id": cid, "type": "catalog"})
    assert r.status_code == 409


async def test_broadcast_catalog_button_is_skipped_for_a_restricted_product(wsa, meta):
    from app.models.broadcast import Broadcast, BroadcastRecipient
    from app.models.template import WhatsAppTemplate
    from app.services import broadcasts
    await wsa.inbound("hi", from_=CUSTOMER)
    await _health_on(wsa)
    await wsa.post("/commerce/products", json={"name": "Paracetamol 500 mg tablets", "price": 4500, "is_visible": True})
    cid = await _conv_id(wsa)
    async with await db_session() as db:
        conv = await db.get(Conversation, uuid.UUID(cid))
        account = await db.get(WhatsAppAccount, conv.account_id)
        tpl = WhatsAppTemplate(tenant_id=account.tenant_id, name="catalog_offer", language="en", category="MARKETING", status="APPROVED",
                               body="Hi {{1}}", buttons=[{"type": "catalog", "text": "View catalog"}], components=[])
        b = Broadcast(tenant_id=account.tenant_id, name="Offer", status="sending", audience={}, total_recipients=1)
        db.add_all([tpl, b])
        await db.flush()
        rec = BroadcastRecipient(tenant_id=account.tenant_id, broadcast_id=b.id, contact_id=conv.contact_id, phone="919811112222", status="pending", variables={})
        db.add(rec)
        await db.commit()
        result = await broadcasts._send_one(db, b, tpl, account, rec)
        assert result == "skipped" and "prescription" in (rec.error or "")
    assert not [m for m in meta.sent if (m.get("template") or {}).get("name") == "catalog_offer"]


async def test_flow_payment_link_with_a_medicine_is_blocked_in_a_health_workspace(wsa):
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        await _health_on(wsa)
        await db.refresh(tenant)
        assert await commerce_guard.payment_text_blocked(db, tenant, "Cough syrup refill") is True
        assert await commerce_guard.payment_text_blocked(db, tenant, "Consultation fee") is False


async def test_autopilot_drops_a_medicine_payment_reminder_in_a_health_workspace(wsa):
    from datetime import timezone as tz
    from app.models.billing import PaymentLink
    from app.services.revenue_autopilot import plays
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(wsa.tenant_id))
        await _health_on(wsa)
        await db.refresh(tenant)
        cutoff = datetime.now(tz.utc) - timedelta(days=3)
        contact = Contact(tenant_id=tenant.id, phone="919811112299", name="Asha Verma")
        db.add(contact)
        await db.flush()
        links = {}
        for desc in ("Cough syrup refill", "Consultation fee"):
            link = PaymentLink(tenant_id=tenant.id, contact_id=contact.id, razorpay_link_id=f"plink_{uuid.uuid4().hex[:10]}",
                               reference_id=uuid.uuid4().hex[:12], short_url="https://rzp.io/x", amount=50000, description=desc, status="created",
                               created_at=cutoff)
            db.add(link)
            links[desc] = link
        await db.commit()
        cands = await plays._payment_recovery(db, tenant, {"after_hours": 24}, datetime.now(tz.utc))
    assert [c.ref_id for c in cands] == [str(links["Consultation fee"].id)]  # the medicine reminder is dropped


def test_summary_hour_zero_is_kept_not_replaced_by_nine():
    from app.services import team_hub
    assert team_hub.hub_settings(Tenant(settings={"team_hub": {"summary_hour": 0}}))["summary_hour"] == 0
    assert team_hub.hub_settings(Tenant(settings={"team_hub": {"summary_hour": 7}}))["summary_hour"] == 7
    assert team_hub.hub_settings(Tenant(settings={}))["summary_hour"] == 9


async def test_guard_card_counts_the_last_seven_days(wsa, meta, monkeypatch):
    from app.models.conversation import Conversation as Conv
    async with await db_session() as db:  # the AI coach is a higher plan; the guards themselves are on every plan
        await db.execute(update(Tenant).where(Tenant.id == uuid.UUID(wsa.tenant_id)).values(plan_id="pro"))
        await db.commit()
    await _enable_ai(wsa)
    Llm(monkeypatch)
    await wsa.inbound("write me a poem about the sea", from_="919800000401")  # out of scope
    await _health_on(wsa)
    await wsa.inbound("tablet kitni baar khau?", from_="919800000402")  # health handoff
    await wsa.inbound("seene mein dard ho raha hai", from_="919800000403")  # emergency
    async with await db_session() as db:
        conv = (await db.execute(select(Conv).where(Conv.tenant_id == uuid.UUID(wsa.tenant_id)).limit(1))).scalar_one()
        now = datetime.now(timezone.utc)
        def out(marker, created):
            return Message(tenant_id=conv.tenant_id, conversation_id=conv.id, direction="out", type="text", body="x", status="sent",
                           sender_type="bot", payload={"auto": marker}, created_at=created)
        db.add(out("guard:commerce_blocked", now))  # counted
        db.add(out("guard:out_of_scope", now - timedelta(days=10)))  # outside the window: not counted
        await db.commit()
    r = await wsa.get("/ai-coach/guards")
    assert r.status_code == 200, r.text
    counts = r.json()
    assert counts["window_days"] == 7
    assert counts["out_of_scope"] == 1
    assert counts["health_handoffs"] == 1
    assert counts["health_emergencies"] == 1
    assert counts["blocked_commerce"] == 1
    assert counts["blocked_output"] == 0
