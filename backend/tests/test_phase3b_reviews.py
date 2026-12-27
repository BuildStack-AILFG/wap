"""Phase 3B Part 2: the review engine. Gated by review_engine (not revenue_autopilot); the same play framework as Phase 3A."""



from __future__ import annotations



import uuid

from datetime import timedelta



from sqlalchemy import select



from app.models.ai_action import AiPendingAction

from app.models.autopilot import AutopilotSend

from app.models.conversation import Conversation, Message

from app.models.contact import Contact

from app.models.tenant import Tenant

from app.services import outbound_webhooks, review_engine

from app.services.revenue_autopilot import engine

from app.services.tools import Actor, approve as approve_tool

from tests.conftest import db_session

from tests.test_automation import _enable_ai, fake_llm, texts

from tests.test_phase3a import _ago, _contact, _link, _template, _tid, _tpl_id

from tests.test_plans_admin import set_plan



LINK = "https://g.page/r/Cabc123/review"

REVIEW_BODY = "Thanks {{1}}! Please rate us on Google: {{2}} Or reply 'Tell us privately' to share feedback with us privately."





async def _setup_review_play(ws, *, plan: str = "pro", link: str = LINK, body: str = REVIEW_BODY) -> str:

    """Pro (or another plan), a valid review link, an approved MARKETING template and the play switched on."""

    await set_plan(ws, plan)

    if link:

        r = await ws.put("/review-engine/settings", json={"google_review_url": link})

        assert r.status_code == 200, r.text

    await _template(ws, "review_ask", category="MARKETING", body=body)

    tpl_id = await _tpl_id(ws, "review_ask")

    r = await ws.put("/review-engine/plays/review_request", json={"template_id": tpl_id})

    assert r.status_code == 200, r.text

    return tpl_id





async def _approve_review_play(ws) -> None:

    r = await ws.post("/review-engine/plays/review_request/approve")

    assert r.status_code == 200, r.text

    reviews = await _review_rows(ws)

    assert len(reviews) == 1, reviews

    rv = await ws.post(f"/review-engine/reviews/{reviews[0].id}/approve")

    assert rv.status_code == 200, rv.text





async def _review_rows(ws) -> list[AiPendingAction]:

    async with await db_session() as db:

        return list((await db.execute(select(AiPendingAction).where(

            AiPendingAction.tenant_id == await _tid(ws), AiPendingAction.tool == "run_review_request", AiPendingAction.status == "pending"))).scalars().all())





async def _run(ws):

    async with await db_session() as db:

        tenant = await db.get(Tenant, await _tid(ws))

        return await engine.run_tenant(tenant.id)





def _review_sends(meta) -> list[dict]:

    return [m for m in meta.sent if m.get("type") == "template" and m["template"]["name"] == "review_ask"]





def _body_text(m: dict) -> str:

    params = next(c for c in m["template"]["components"] if c["type"] == "body")["parameters"]

    return " ".join(p["text"] for p in params)





# ---- gating --------------------------------------------------------------------------------------------------------------



async def test_starter_and_growth_get_402_on_every_review_route(wsa):

    for plan in ("starter", "growth", "free"):

        await set_plan(wsa, plan)

        assert (await wsa.get("/review-engine/overview")).status_code == 402, plan

        assert (await wsa.get("/review-engine/stats")).status_code == 402, plan

        assert (await wsa.put("/review-engine/settings", json={"google_review_url": LINK})).status_code == 402, plan

        assert (await wsa.post("/review-engine/plays/review_request/approve")).status_code == 402, plan





async def test_pro_and_premium_get_200_and_pro_has_no_revenue_autopilot(wsa):

    for plan in ("pro", "premium"):

        await set_plan(wsa, plan)

        assert (await wsa.get("/review-engine/overview")).status_code == 200, plan

        assert (await wsa.get("/review-engine/stats")).status_code == 200, plan

    await set_plan(wsa, "pro")

    assert (await wsa.get("/revenue-autopilot/overview")).status_code == 402  # the revenue feature is still off on Pro





async def test_only_review_request_is_served_under_review_engine(wsa):

    await set_plan(wsa, "pro")

    assert (await wsa.post("/review-engine/plays/payment_recovery/approve")).status_code == 404





# ---- the link ------------------------------------------------------------------------------------------------------------



async def test_review_link_must_be_https_and_on_google(wsa):

    await set_plan(wsa, "pro")

    for bad in ("http://g.page/r/x", "https://example.com/review", "not a url", "https://g.page.evil.com/x", "javascript:alert(1)"):

        r = await wsa.put("/review-engine/settings", json={"google_review_url": bad})

        assert r.status_code == 400, bad

    assert (await wsa.put("/review-engine/settings", json={"google_review_url": LINK})).status_code == 200

    overview = (await wsa.get("/review-engine/overview")).json()

    assert overview["review_link"] == LINK and overview["review_link_valid"] is True





def test_valid_review_url_accepts_google_hosts_only():

    assert review_engine.valid_review_url("https://g.page/r/abc/review")

    assert review_engine.valid_review_url("https://maps.app.goo.gl/xyz")

    assert review_engine.valid_review_url("https://www.google.com/maps/place/x")

    assert not review_engine.valid_review_url("https://g.page.evil.com/x")

    assert not review_engine.valid_review_url("http://g.page/x")

    assert not review_engine.valid_review_url(None)





async def test_a_missing_link_or_a_template_without_the_private_offer_blocks_the_play(wsa, frozen_clock):

    await _setup_review_play(wsa, link="")

    await wsa.post("/review-engine/plays/review_request/approve")

    assert (await wsa.get("/review-engine/overview")).json()["problem"] == "review_link_missing"

    await wsa.put("/review-engine/settings", json={"google_review_url": LINK})

    await _template(wsa, "review_no_private", category="MARKETING", body="Thanks {{1}}! Rate us: {{2}}")

    await wsa.put("/review-engine/plays/review_request", json={"template_id": await _tpl_id(wsa, "review_no_private")})

    await wsa.post("/review-engine/plays/review_request/approve")  # a changed template needs a fresh approval (3A rule)

    assert (await wsa.get("/review-engine/overview")).json()["problem"] == "review_template_missing_private_offer"





# ---- the play: first-batch review, send, caps ---------------------------------------------------------------------------



async def test_the_review_play_runs_on_pro_after_the_first_batch_review(wsa, meta, frozen_clock):

    await _setup_review_play(wsa)

    cid = await _contact(wsa, "Asha Rao")

    await _link(wsa, cid, created_at=_ago(hours=40), status="paid", paid_at=_ago(hours=30), tag="rv1")

    await _approve_review_play(wsa)

    await _run(wsa)

    sent = _review_sends(meta)

    assert len(sent) == 1

    assert LINK in _body_text(sent[0])





async def test_every_customer_gets_the_link_whatever_they_replied_before(wsa, meta, frozen_clock):

    """Google policy: no gating. A customer who complained still gets the same message with the same link."""

    await _setup_review_play(wsa)

    happy = await _contact(wsa, "Happy Customer")

    unhappy = await _contact(wsa, "Unhappy Customer", custom={"rating": "1"})

    await _link(wsa, happy, created_at=_ago(hours=40), status="paid", paid_at=_ago(hours=30), tag="rv2")

    await _link(wsa, unhappy, created_at=_ago(hours=40), status="paid", paid_at=_ago(hours=30), tag="rv3")

    await _approve_review_play(wsa)

    async with await db_session() as db:  # the unhappy customer has written something negative first

        conv = Conversation(tenant_id=await _tid(wsa), contact_id=unhappy, account_id=(await _account(wsa)).id, status="open",

                            last_inbound_at=_ago(hours=35), last_message_at=_ago(hours=35), last_message_preview="terrible")

        db.add(conv)

        await db.commit()

    await _run(wsa)

    sent = _review_sends(meta)

    assert len(sent) == 2

    assert all(LINK in _body_text(m) for m in sent)





async def _account(ws):

    async with await db_session() as db:

        from app.models.whatsapp_account import WhatsAppAccount

        return (await db.execute(select(WhatsAppAccount).where(WhatsAppAccount.tenant_id == await _tid(ws)))).scalars().first()





async def test_one_request_per_customer_per_90_days(wsa, meta, frozen_clock):

    await _setup_review_play(wsa)

    fresh = await _contact(wsa, "Fresh Buyer")

    repeat = await _contact(wsa, "Repeat Buyer")

    await _link(wsa, fresh, created_at=_ago(hours=40), status="paid", paid_at=_ago(hours=30), tag="rv4a")

    await _link(wsa, repeat, created_at=_ago(hours=40), status="paid", paid_at=_ago(hours=30), tag="rv4b")

    async with await db_session() as db:  # the repeat buyer was already asked 60 days ago (inside the 90-day window)

        db.add(AutopilotSend(tenant_id=await _tid(wsa), play_key="review_request", contact_id=repeat, ref_type="contact", ref_id=str(repeat),

                             in_window=False, cost_estimate=80, sent_at=_ago(days=60), outcome="sent", recovered_amount=0))

        await db.commit()

    await _approve_review_play(wsa)  # the first batch is the fresh buyer only

    await _run(wsa)

    sent = _review_sends(meta)

    assert len(sent) == 1  # the fresh buyer only; the repeat buyer is inside the 90-day window





async def test_only_recent_paid_links_and_won_deals_are_eligible(wsa, meta, frozen_clock):

    await _setup_review_play(wsa)

    old = await _contact(wsa, "Long Ago")

    await _link(wsa, old, created_at=_ago(days=60), status="paid", paid_at=_ago(days=45), tag="rv5")

    r = await wsa.post("/review-engine/plays/review_request/approve")

    assert r.status_code == 200

    assert await _review_rows(wsa) == []  # nobody inside the lookback: no first-batch review to show

    await _run(wsa)

    assert _review_sends(meta) == []  # outside the 30-day lookback: switching the play on never mails the whole history





async def test_the_reviews_card_numbers(wsa, meta, frozen_clock):

    await _setup_review_play(wsa)

    cid = await _contact(wsa, "Card Customer")

    await _link(wsa, cid, created_at=_ago(hours=40), status="paid", paid_at=_ago(hours=30), tag="rv6")

    await _approve_review_play(wsa)

    await _run(wsa)

    stats = (await wsa.get("/review-engine/stats")).json()

    assert stats["requests_sent_30d"] == 1

    assert stats["link_clicks"] is None and "click" in stats["link_clicks_note"].lower()





# ---- private feedback -----------------------------------------------------------------------------------------------------



def test_private_feedback_matches_the_offer_and_not_a_public_review():

    assert review_engine.is_private_feedback("Tell us privately: the delivery was late")

    assert review_engine.is_private_feedback("tell us PRIVATELY")

    assert not review_engine.is_private_feedback("I left you a 5 star review on Google")

    assert not review_engine.is_private_feedback(None)





async def test_private_feedback_goes_to_a_human_and_is_never_auto_answered(wsa, meta, monkeypatch, frozen_clock):

    await set_plan(wsa, "pro")

    await _enable_ai(wsa)

    calls: list = []

    fake_llm(monkeypatch, reply="An automatic answer")

    real = fake_llm

    events: list = []



    async def record(tenant_id, event, data):

        events.append(event)



    monkeypatch.setattr(outbound_webhooks, "emit", record)

    await wsa.inbound("Tell us privately: the delivery was late and the box was damaged", from_="919811115555")

    assert "An automatic answer" not in texts(meta)

    assert texts(meta) == []  # no automatic reply of any kind

    async with await db_session() as db:

        msg = (await db.execute(select(Message).where(Message.tenant_id == await _tid(wsa), Message.direction == "in")

                                .order_by(Message.created_at.desc()).limit(1))).scalar_one()

        assert msg.payload.get("private_feedback") is True

        conv = await db.get(Conversation, msg.conversation_id)

        assert conv.inbox_status == "intervened"

        assert "private-feedback" in (conv.labels or []) and "needs-human" in (conv.labels or [])

    assert "private_feedback_received" in events

    assert (await wsa.get("/review-engine/stats")).json()["private_feedback_90d"] == 1





async def test_private_feedback_is_not_served_on_starter(wsa, meta, monkeypatch):

    await set_plan(wsa, "starter")

    await wsa.inbound("Tell us privately: all good", from_="919811116666")

    # Starter has no review_engine: the words are an ordinary message, handled as before (no private-feedback label).

    async with await db_session() as db:

        msg = (await db.execute(select(Message).where(Message.tenant_id == await _tid(wsa), Message.direction == "in")

                                .order_by(Message.created_at.desc()).limit(1))).scalar_one()

        assert not (msg.payload or {}).get("private_feedback")





async def test_the_review_tool_is_a_costly_admin_action_gated_by_review_engine(wsa):

    from app.services.tools.core import REGISTRY

    spec = REGISTRY["run_review_request"]

    assert spec.feature == "review_engine" and spec.risk == "costly" and spec.min_role == "admin"

    assert REGISTRY["run_play"].feature == "revenue_autopilot"



# ---- Part A (3B.1 item 3): private feedback by the quick-reply tap first, the typed phrase as fallback ----------------------------

def test_private_reply_matches_a_tapped_quick_reply_first_and_the_phrase_as_fallback():
    from types import SimpleNamespace as NS

    tap = NS(type="button", body="Tell us privately", payload={"reply_id": "Tell us privately", "kind": "template_button"})
    assert review_engine.is_private_reply(tap)
    title_only = NS(type="button", body="Tell us privately", payload={"reply_id": None, "reply_title": "Tell us privately"})
    assert review_engine.is_private_reply(title_only)
    other_tap = NS(type="button", body="Book a slot", payload={"reply_id": "Book a slot", "kind": "template_button"})
    assert not review_engine.is_private_reply(other_tap)
    typed = NS(type="text", body="tell us PRIVATELY: parking was hard", payload={})
    assert review_engine.is_private_reply(typed)
    assert not review_engine.is_private_reply(NS(type="text", body="Yes please", payload={}))
    assert not review_engine.is_private_reply(NS(type="image", body="Tell us privately", payload={}))


async def test_tapping_the_private_quick_reply_goes_to_a_human(wsa, meta, monkeypatch, frozen_clock):
    await set_plan(wsa, "pro")
    await _enable_ai(wsa)
    fake_llm(monkeypatch, reply="An automatic answer")
    tap = {"button": {"text": "Tell us privately", "payload": "Tell us privately"}}
    await wsa.inbound("Tell us privately", from_="919811117001", msg_type="button", extra=tap)
    assert "An automatic answer" not in texts(meta) and texts(meta) == []
    async with await db_session() as db:
        msg = (await db.execute(select(Message).where(Message.tenant_id == await _tid(wsa), Message.direction == "in")
                                .order_by(Message.created_at.desc()).limit(1))).scalar_one()
        assert msg.type == "button" and msg.payload.get("private_feedback") is True
        conv = await db.get(Conversation, msg.conversation_id)
        assert conv.inbox_status == "intervened"


async def test_another_quick_reply_is_not_private_feedback(wsa, meta, monkeypatch, frozen_clock):
    await set_plan(wsa, "pro")
    other = {"button": {"text": "Book a slot", "payload": "Book a slot"}}
    await wsa.inbound("Book a slot", from_="919811117002", msg_type="button", extra=other)
    async with await db_session() as db:
        msg = (await db.execute(select(Message).where(Message.tenant_id == await _tid(wsa), Message.direction == "in")
                                .order_by(Message.created_at.desc()).limit(1))).scalar_one()
        assert not (msg.payload or {}).get("private_feedback")


async def test_after_private_feedback_the_ai_stays_paused_for_later_messages(wsa, meta, monkeypatch, frozen_clock):
    await set_plan(wsa, "pro")
    await _enable_ai(wsa)
    fake_llm(monkeypatch, reply="An automatic answer")
    await wsa.inbound("Tell us privately: the box was damaged", from_="919811117003")
    await wsa.inbound("Any update on this?", from_="919811117003")
    assert "An automatic answer" not in texts(meta) and texts(meta) == []
    async with await db_session() as db:
        msg = (await db.execute(select(Message).where(Message.tenant_id == await _tid(wsa), Message.direction == "in")
                                .order_by(Message.created_at.desc()).limit(1))).scalar_one()
        conv = await db.get(Conversation, msg.conversation_id)
        assert conv.inbox_status == "intervened"


# ---- Part A (3B.1 item 4): the review template is drafted with its link variable and quick reply, shows its status, and gates the play

async def test_review_template_draft_has_the_link_variable_and_the_private_quick_reply(wsa, frozen_clock):
    await set_plan(wsa, "pro")
    r = await wsa.post("/review-engine/template/draft")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "draft"
    async with await db_session() as db:
        from app.models.template import WhatsAppTemplate
        row = await db.get(WhatsAppTemplate, uuid.UUID(body["id"]))
        assert row.category == "MARKETING" and row.status == "draft"
        assert "{{2}}" in row.body and "Tell us privately" in row.body  # {{1}} first name, {{2}} the review link
        assert row.buttons == [{"type": "quick_reply", "text": "Tell us privately"}]
    ov = (await wsa.get("/review-engine/overview")).json()
    assert ov["template"] == {"id": body["id"], "name": body["name"], "status": "draft", "source": "draft", "rejection_reason": None}


async def test_the_review_play_does_not_start_until_its_template_is_approved(wsa, frozen_clock):
    await set_plan(wsa, "pro")
    draft = (await wsa.post("/review-engine/template/draft")).json()
    await wsa.put("/review-engine/settings", json={"google_review_url": "https://g.page/r/qa-test/review"})
    r = await wsa.put("/review-engine/plays/review_request", json={"template_id": draft["id"]})
    assert r.status_code == 200, r.text
    refused = await wsa.post("/review-engine/plays/review_request/approve")
    assert refused.status_code >= 400 and "template_not_approved" in refused.text
    ov = (await wsa.get("/review-engine/overview")).json()
    assert ov["status"] != "Active"
