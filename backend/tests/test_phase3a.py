"""Phase 3A: revenue autopilot. Plays and audiences, standing authorization and the first-batch review, caps, budget, quiet hours,
compliance, attribution, gating and the ROI section.

Clock: FROZEN_NOW is Friday 10:00 Asia/Kolkata (04:30 UTC), inside quiet hours. Data is written with explicit timestamps relative
to that clock. Meta is the shared FakeMeta from conftest, so every send is recorded in `meta.sent`.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.ai_action import AiPendingAction
from app.models.autopilot import AutopilotPlay, AutopilotSend, AutopilotSnapshot
from app.models.billing import PaymentLink
from app.models.contact import Contact
from app.models.conversation import Conversation
from app.models.pipeline import Deal, PipelineStage
from app.models.template import WhatsAppTemplate
from app.models.tenant import Tenant
from app.models.whatsapp_account import WhatsAppAccount
from app.services.whatsapp import messaging
from app.services.revenue_autopilot import engine
from app.services.revenue_autopilot import plays as P
from app.services.tools import Actor, approve as approve_tool, execute
from app.services.ai import agent as ai_agent
from tests.conftest import FROZEN_NOW, db_session
from tests.test_plans_admin import set_plan  # noqa: F401

_seq = {"n": 0}


def _phone() -> str:
    _seq["n"] += 1
    return f"9199{_seq['n']:08d}"


def _ago(**kw) -> datetime:
    return FROZEN_NOW - timedelta(**kw)


async def _tid(ws) -> uuid.UUID:
    return uuid.UUID(ws.tenant_id)


async def _account(db, tid) -> WhatsAppAccount:
    return (await db.execute(select(WhatsAppAccount).where(WhatsAppAccount.tenant_id == tid))).scalars().first()


async def _contact(ws, name="Asha Rao", *, opt_in=True, opted_out=False, custom=None) -> uuid.UUID:
    async with await db_session() as db:
        c = Contact(tenant_id=await _tid(ws), name=name, phone=_phone(), whatsapp_opt_in=opt_in, opted_out=opted_out, tags=[],
                    custom_fields=custom or {}, ad_attribution={}, source="manual")
        db.add(c)
        await db.commit()
        return c.id


async def _template(ws, name: str, category: str = "UTILITY", body: str = "Hi {{1}}, your amount {{2}} is pending: {{3}}", status: str = "approved") -> str:
    async with await db_session() as db:
        tid = await _tid(ws)
        acc = await _account(db, tid)
        tpl = WhatsAppTemplate(tenant_id=tid, account_id=acc.id, name=name, language="en", category=category, body=body,
                               body_examples=["Asha", "Rs 499", "https://rzp.io/x"], header_type="none", buttons=[], components=[],
                               status=status, footer=None)
        db.add(tpl)
        await db.commit()
        return str(tpl.id)


async def _link(ws, contact_id, *, created_at: datetime, amount: int = 49900, status: str = "created", paid_at: datetime | None = None,
                tag: str = "") -> uuid.UUID:
    async with await db_session() as db:
        tag = tag or uuid.uuid4().hex[:8]
        link = PaymentLink(tenant_id=await _tid(ws), contact_id=contact_id, razorpay_link_id=f"plink_{tag}", reference_id=f"ref_{tag}",
                           short_url="https://rzp.io/i/abc", amount=amount, currency="INR", status=status, created_at=created_at, paid_at=paid_at,
                           source="manual")
        db.add(link)
        await db.commit()
        return link.id


async def _conv(ws, contact_id, *, last_inbound: datetime | None, last_message: datetime | None) -> uuid.UUID:
    async with await db_session() as db:
        tid = await _tid(ws)
        acc = await _account(db, tid)
        conv = Conversation(tenant_id=tid, account_id=acc.id, contact_id=contact_id, status="open", inbox_status="bot", labels=[],
                            unread_count=0, last_inbound_at=last_inbound, last_message_at=last_message)
        db.add(conv)
        await db.commit()
        return conv.id


async def _deal(ws, contact_id, *, value: int, updated: datetime, probability: int = 20, status: str = "open") -> uuid.UUID:
    async with await db_session() as db:
        tid = await _tid(ws)
        stage = PipelineStage(tenant_id=tid, name=f"S{probability}", position=0, kind="open", probability=probability)
        db.add(stage)
        await db.flush()
        d = Deal(tenant_id=tid, contact_id=contact_id, stage_id=stage.id, title="Quote", value=value, currency="INR", status=status,
                 position=0, source="manual", updated_at=updated)
        db.add(d)
        await db.commit()
        return d.id


async def _play(ws, key: str) -> AutopilotPlay | None:
    async with await db_session() as db:
        return await engine.play_row(db, await _tid(ws), key)


async def _sends(ws, key: str | None = None) -> list[AutopilotSend]:
    async with await db_session() as db:
        q = select(AutopilotSend).where(AutopilotSend.tenant_id == await _tid(ws))
        if key:
            q = q.where(AutopilotSend.play_key == key)
        return list((await db.execute(q.order_by(AutopilotSend.sent_at))).scalars().all())


async def _reviews(ws) -> list[AiPendingAction]:
    async with await db_session() as db:
        return list((await db.execute(select(AiPendingAction).where(AiPendingAction.tenant_id == await _tid(ws),
                                                                    AiPendingAction.tool == "run_play", AiPendingAction.status == "pending"))).scalars().all())


async def _run_now(ws) -> dict:
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(ws))
        return await engine.run_tenant(tenant.id)


async def _set_quality(ws, rating: str) -> None:
    async with await db_session() as db:
        acc = await _account(db, await _tid(ws))
        acc.quality_rating = rating
        await db.commit()


async def _premium(ws) -> None:
    await set_plan(ws, "premium")


async def _approve_with_review(ws, key: str) -> str:
    """Owner approves the play and then approves its first-batch review. Returns the review id."""
    r = await ws.post(f"/revenue-autopilot/plays/{key}/approve")
    assert r.status_code == 200, r.text
    reviews = [x for x in await _reviews(ws) if x.args.get("play_key") == key]
    assert len(reviews) == 1, reviews
    rv = await ws.post(f"/revenue-autopilot/reviews/{reviews[0].id}/approve")
    assert rv.status_code == 200, rv.text
    return str(reviews[0].id)


# ---- gating ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("plan_id", ["starter", "growth", "pro"])
async def test_plans_without_the_feature_get_402_on_every_new_route(wsa, plan_id):
    await set_plan(wsa, plan_id)
    assert (await wsa.get("/revenue-autopilot/overview")).status_code == 402
    assert (await wsa.get("/revenue-autopilot/plays/payment_recovery/preview")).status_code == 402
    assert (await wsa.post("/revenue-autopilot/pause-all", json={"paused": True})).status_code == 402


async def test_premium_gets_the_routes(wsa, frozen_clock):
    await _premium(wsa)
    r = await wsa.get("/revenue-autopilot/overview")
    assert r.status_code == 200, r.text
    body = r.json()
    assert {p["key"] for p in body["plays"]} == {"payment_recovery", "lead_followup", "win_back", "renewal_reminder"}
    assert body["paused_all"] is False


async def test_run_play_is_gated_by_feature_key(wsa, frozen_clock):
    await set_plan(wsa, "pro")
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        res = await execute(db, tenant, Actor("system"), "run_play", {"play_key": "payment_recovery"})
    assert not res.ok and res.error_code == "feature_not_included"


# ---- audiences ----------------------------------------------------------------------------------------------------------------

async def test_payment_recovery_audience_filters_age_status_optout_and_tenant(wsa, other, frozen_clock):
    await _premium(wsa)
    old = await _contact(wsa, "Asha Rao")
    link_old = await _link(wsa, old, created_at=_ago(hours=30))
    await _link(wsa, old, created_at=_ago(hours=30), status="paid", paid_at=_ago(hours=20), tag="paid")  # paid: excluded
    await _link(wsa, await _contact(wsa, "Young Link"), created_at=_ago(hours=2))  # under 24h: excluded
    await _link(wsa, await _contact(wsa, "Opted Out", opted_out=True), created_at=_ago(hours=40))  # opted out: excluded
    await _link(other, await _contact(other, "Other Tenant"), created_at=_ago(hours=40))  # another workspace: excluded
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        cands = await P.audience(db, tenant, "payment_recovery", {}, FROZEN_NOW)
    assert [str(c.ref_id) for c in cands] == [str(link_old)]
    assert cands[0].amount == 49900 and cands[0].row["first_name"] == "Asha"


async def test_lead_followup_audience_conversation_and_deal_rules(wsa, frozen_clock):
    await _premium(wsa)
    quiet = await _contact(wsa, "Quiet Lead")
    await _conv(wsa, quiet, last_inbound=_ago(days=3), last_message=_ago(days=2))  # business replied, then 2 days quiet: included
    customer_last = await _contact(wsa, "Waiting For Reply")
    await _conv(wsa, customer_last, last_inbound=_ago(days=3), last_message=_ago(days=3))  # customer spoke last: excluded
    cold = await _contact(wsa, "Idle Deal")
    await _deal(wsa, cold, value=250000, updated=_ago(days=4), probability=20)  # early deal, idle 4 days: included
    won_idle = await _contact(wsa, "Won Deal")
    await _deal(wsa, won_idle, value=1000, updated=_ago(days=10), probability=20, status="won")  # not open: excluded
    late = await _contact(wsa, "Late Stage")
    await _deal(wsa, late, value=1000, updated=_ago(days=10), probability=80)  # late stage: excluded
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        cands = await P.audience(db, tenant, "lead_followup", {}, FROZEN_NOW)
    names = sorted(c.contact.name for c in cands)
    assert names == ["Idle Deal", "Quiet Lead"]
    deal = next(c for c in cands if c.ref_type == "deal")
    assert deal.amount == 250000


async def test_win_back_audience_lapsed_paying_customers_only(wsa, frozen_clock):
    await _premium(wsa)
    lapsed = await _contact(wsa, "Lapsed Customer")
    await _link(wsa, lapsed, created_at=_ago(days=101), status="paid", paid_at=_ago(days=100), tag="w1")
    recent = await _contact(wsa, "Recent Buyer")
    await _link(wsa, recent, created_at=_ago(days=10), status="paid", paid_at=_ago(days=9), tag="w2")
    talking = await _contact(wsa, "Lapsed But Talking")
    await _link(wsa, talking, created_at=_ago(days=101), status="paid", paid_at=_ago(days=100), tag="w3")
    await _conv(wsa, talking, last_inbound=_ago(days=5), last_message=_ago(days=5))
    never = await _contact(wsa, "Never Paid")  # no paid link or order: excluded
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        cands = await P.audience(db, tenant, "win_back", {}, FROZEN_NOW)
        median = await P.median_paid_paise(db, tenant, FROZEN_NOW)
    assert [c.contact.name for c in cands] == ["Lapsed Customer"]
    assert median == 49900


async def test_renewal_reminder_custom_field_and_cycle_paths(wsa, frozen_clock):
    await _premium(wsa)
    soon = await _contact(wsa, "Renews Soon", custom={"membership_expiry": "2026-12-20"})  # 2 days: included
    far = await _contact(wsa, "Renews Later", custom={"membership_expiry": "2027-02-01"})  # out of range: excluded
    bad = await _contact(wsa, "Bad Date", custom={"membership_expiry": "soon-ish"})  # not a date: excluded
    await _contact(wsa, "No Field")
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        cands = await P.audience(db, tenant, "renewal_reminder", {"date_field": "membership_expiry", "within_days": 3}, FROZEN_NOW)
        assert [c.contact.name for c in cands] == ["Renews Soon"]
        assert cands[0].ref_id == "2026-12-20"
        # cycle path: last paid 28 days ago, 30-day cycle, horizon 3 days -> due in 2 days
        cyc = await _contact(wsa, "Cycle Member")
        await _link(wsa, cyc, created_at=_ago(days=29), status="paid", paid_at=_ago(days=28), tag="cyc")
        cands = await P.audience(db, tenant, "renewal_reminder", {"date_field": "", "cycle_days": 30, "within_days": 3}, FROZEN_NOW)
        assert [c.contact.name for c in cands] == ["Cycle Member"]
    assert soon and far and bad


# ---- standing authorization and the first-batch review --------------------------------------------------------------------------

async def test_approving_a_play_sends_nothing_and_creates_one_review_of_five(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_reminder")
    tpl_id = await _tpl_id(wsa, "pay_reminder")
    for i in range(7):
        c = await _contact(wsa, f"Customer{i} Name")
        await _link(wsa, c, created_at=_ago(hours=30), tag=f"rv{i}")
    assert (await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": tpl_id})).status_code == 200
    r = await wsa.post("/revenue-autopilot/plays/payment_recovery/approve")
    assert r.status_code == 200, r.text
    assert r.json()["review_approval_id"]
    assert meta.sent == []
    reviews = await _reviews(wsa)
    assert len(reviews) == 1
    preview = reviews[0].args["preview"]
    assert len(preview) == 5
    assert all(set(p) >= {"first_name", "text"} for p in preview)
    assert "phone" not in json.dumps(reviews[0].args).lower()
    assert (await _play(wsa, "payment_recovery")).first_batch_status == "pending"
    # a second tick does not create a second review, and still sends nothing
    await _run_now(wsa)
    await _run_now(wsa)
    assert len(await _reviews(wsa)) == 1
    assert meta.sent == []


async def _tpl_id(ws, name: str) -> str:
    async with await db_session() as db:
        return str((await db.execute(select(WhatsAppTemplate.id).where(WhatsAppTemplate.tenant_id == await _tid(ws),
                                                                      WhatsAppTemplate.name == name))).scalar_one())


async def test_approved_review_lets_the_scheduled_run_send_within_caps(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_reminder")
    tpl_id = await _tpl_id(wsa, "pay_reminder")
    for i in range(4):
        c = await _contact(wsa, f"Pay{i} Name")
        await _link(wsa, c, created_at=_ago(hours=30), tag=f"go{i}")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": tpl_id, "settings": {"after_hours": 24}})
    await _approve_with_review(wsa, "payment_recovery")
    before = len(meta.sent)
    stats = await _run_now(wsa)
    assert stats["runs"] == 1
    sent = [m for m in meta.sent[before:]]
    assert len(sent) == 4  # daily cap 50: all four eligible
    rows = await _sends(wsa, "payment_recovery")
    assert {r.outcome for r in rows} == {"sent"}
    play_id = (await _play(wsa, "payment_recovery")).id
    assert all(r.authorization_id == play_id for r in rows)


async def test_rejecting_the_first_batch_pauses_the_play_and_nothing_sends(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_reject")
    await _contact(wsa, "Reject Me")
    await _link(wsa, (await _contact(wsa, "Reject Link")), created_at=_ago(hours=30), tag="rj")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_reject")})
    await wsa.post("/revenue-autopilot/plays/payment_recovery/approve")
    rv = (await _reviews(wsa))[0]
    r = await wsa.post(f"/revenue-autopilot/reviews/{rv.id}/reject")
    assert r.status_code == 200, r.text
    play = await _play(wsa, "payment_recovery")
    assert play.status == "paused" and play.first_batch_status == "rejected"
    before = len(meta.sent)
    await _run_now(wsa)
    assert len(meta.sent) == before


async def test_without_authorization_run_play_creates_a_normal_pending_approval(wsa, frozen_clock):
    await _premium(wsa)
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        res = await execute(db, tenant, Actor("user", user_id=wsa.user_id, role="owner"), "run_play", {"play_key": "win_back"})
    assert res.status == "pending_approval" and res.approval_id
    assert await _sends(wsa) == []


async def test_paused_and_revoked_plays_never_send(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_pause")
    c = await _contact(wsa, "Pause Me")
    await _link(wsa, c, created_at=_ago(hours=30), tag="pz")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_pause")})
    await _approve_with_review(wsa, "payment_recovery")
    assert (await wsa.post("/revenue-autopilot/plays/payment_recovery/pause")).status_code == 200
    before = len(meta.sent)
    await _run_now(wsa)
    assert len(meta.sent) == before
    assert (await wsa.post("/revenue-autopilot/plays/payment_recovery/approve")).status_code == 200  # resumes, rules unchanged
    assert (await _play(wsa, "payment_recovery")).status == "active"
    assert (await wsa.post("/revenue-autopilot/plays/payment_recovery/revoke")).status_code == 200
    await _run_now(wsa)
    assert len(meta.sent) == before
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        res = await execute(db, tenant, Actor("system"), "run_play", {"play_key": "payment_recovery"})
    assert res.status == "pending_approval" or res.error_code == "not_active"


async def test_changing_caps_or_template_invalidates_the_authorization(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_stale")
    c = await _contact(wsa, "Stale Name")
    await _link(wsa, c, created_at=_ago(hours=30), tag="st")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_stale")})
    await _approve_with_review(wsa, "payment_recovery")
    assert (await wsa.put("/revenue-autopilot/settings", json={"daily_caps": {"payment_recovery": 10}})).status_code == 200
    assert (await _play(wsa, "payment_recovery")).status == "needs_reapproval"
    before = len(meta.sent)
    await _run_now(wsa)
    assert len(meta.sent) == before
    # template change (body edit) also needs a new approval
    await _approve_with_review_again(wsa, "payment_recovery")
    async with await db_session() as db:
        tpl = await db.get(WhatsAppTemplate, uuid.UUID(await _tpl_id(wsa, "pay_stale")))
        tpl.body = "Hi {{1}}, please pay {{2}} here: {{3}} today."
        await db.commit()
    await _run_now(wsa)
    assert (await _play(wsa, "payment_recovery")).status == "needs_reapproval"
    assert len(meta.sent) == before


async def test_review_approved_while_paused_is_refused_cleanly_then_recreated(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_paused")
    await _link(wsa, await _contact(wsa, "Paused Name"), created_at=_ago(hours=30), tag="pz")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_paused")})
    assert (await wsa.post("/revenue-autopilot/plays/payment_recovery/approve")).status_code == 200
    reviews = [x for x in await _reviews(wsa) if x.args.get("play_key") == "payment_recovery"]
    assert len(reviews) == 1
    assert (await wsa.post("/revenue-autopilot/pause-all", json={"paused": True, "reason": "owner"})).status_code == 200
    r = await wsa.post(f"/revenue-autopilot/reviews/{reviews[0].id}/approve")
    assert r.status_code == 409, r.text  # refused cleanly: never a server error, and nothing is sent
    assert meta.sent == []
    assert (await wsa.post("/revenue-autopilot/pause-all", json={"paused": False, "reason": "owner"})).status_code == 200
    await _run_now(wsa)  # the scheduler recreates the first-batch review after the refusal
    fresh = [x for x in await _reviews(wsa) if x.args.get("play_key") == "payment_recovery"]
    assert len(fresh) == 1
    assert (await wsa.post(f"/revenue-autopilot/reviews/{fresh[0].id}/approve")).status_code == 200
    await _run_now(wsa)
    assert len(meta.sent) == 1


async def _approve_with_review_again(ws, key: str) -> None:
    r = await ws.post(f"/revenue-autopilot/plays/{key}/approve")
    assert r.status_code == 200, r.text
    for rv in [x for x in await _reviews(ws) if x.args.get("play_key") == key]:
        await ws.post(f"/revenue-autopilot/reviews/{rv.id}/approve")


async def test_template_must_be_approved_and_of_the_play_category(wsa, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pending_one", status="pending")
    await _template(wsa, "marketing_pay", category="MARKETING", body="Pay {{1}} {{2}} {{3}}")
    await _template(wsa, "utility_win", category="UTILITY", body="Come back {{1}} {{2}}")
    pend = await _tpl_id(wsa, "pending_one")
    r = await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": pend})
    assert r.status_code == 200  # saving a pending template is allowed; approval refuses it
    assert (await wsa.post("/revenue-autopilot/plays/payment_recovery/approve")).json()["detail"]["code"] == "template_not_approved"
    bad_cat = await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "marketing_pay")})
    assert bad_cat.status_code == 400 and bad_cat.json()["detail"]["code"] == "template_category"
    bad_cat2 = await wsa.put("/revenue-autopilot/plays/win_back", json={"template_id": await _tpl_id(wsa, "utility_win")})
    assert bad_cat2.status_code == 400 and bad_cat2.json()["detail"]["code"] == "template_category"


async def test_approving_without_a_template_says_so(wsa, frozen_clock):
    await _premium(wsa)
    r = await wsa.post("/revenue-autopilot/plays/renewal_reminder/approve")
    assert r.status_code == 400 and r.json()["detail"]["code"] == "template_missing"


# ---- caps, budget, quiet hours, the 72h gap ----------------------------------------------------------------------------------

async def test_per_play_daily_cap_limits_sends(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_cap")
    for i in range(3):
        await _link(wsa, await _contact(wsa, f"Cap{i} Name"), created_at=_ago(hours=30), tag=f"cap{i}")
    await wsa.put("/revenue-autopilot/settings", json={"daily_caps": {"payment_recovery": 2}})
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_cap")})
    await _approve_with_review(wsa, "payment_recovery")
    before = len(meta.sent)
    await _run_now(wsa)
    assert len(meta.sent) - before == 2
    skips = [r for r in await _sends(wsa, "payment_recovery") if r.outcome == "skipped"]
    assert skips == []  # cap skips are counted, not written as rows


async def test_monthly_budget_stops_sends_at_the_limit(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_budget")
    for i in range(2):
        await _link(wsa, await _contact(wsa, f"Bud{i} Name"), created_at=_ago(hours=30), tag=f"bud{i}")
    await wsa.put("/revenue-autopilot/settings", json={"monthly_budget_paise": 15})  # one UTILITY estimate (15 paise) fits
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_budget")})
    await _approve_with_review(wsa, "payment_recovery")
    before = len(meta.sent)
    await _run_now(wsa)
    assert len(meta.sent) - before == 1


async def test_quiet_hours_send_nothing_outside_10_to_20(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_quiet")
    await _link(wsa, await _contact(wsa, "Quiet Name"), created_at=_ago(hours=30), tag="qh")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_quiet")})
    await _approve_with_review(wsa, "payment_recovery")
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        play = await engine.play_row(db, tenant.id, "payment_recovery")
        night = FROZEN_NOW + timedelta(hours=11)  # 21:00 local
        early = FROZEN_NOW - timedelta(minutes=31)  # 09:29 local
        assert (await engine.run_batch(db, tenant, play, night))["quiet_hours"] is True
        assert (await engine.run_batch(db, tenant, play, early))["quiet_hours"] is True
        assert len(meta.sent) == 0
        out = await engine.run_batch(db, tenant, play, FROZEN_NOW)  # 10:00 local is inside
        await db.commit()
    assert out["sent"] == 1


async def test_contact_gets_one_autopilot_message_per_72_hours_across_plays(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_gap")
    c = await _contact(wsa, "Gap Name")
    await _link(wsa, c, created_at=_ago(hours=30), tag="gap")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_gap")})
    await _approve_with_review(wsa, "payment_recovery")
    async with await db_session() as db:  # a win-back message to the same contact 10 hours ago (another play)
        db.add(AutopilotSend(tenant_id=await _tid(wsa), play_key="win_back", contact_id=c, ref_type="contact", ref_id=str(c),
                             sent_at=FROZEN_NOW - timedelta(hours=10), outcome="sent", cost_estimate=80, recovered_amount=0))
        await db.commit()
    before = len(meta.sent)
    await _run_now(wsa)
    assert len(meta.sent) == before
    rows = [r for r in await _sends(wsa, "payment_recovery") if r.outcome == "skipped"]
    assert rows and rows[0].skipped_reason == "contact_gap"


async def test_reminders_are_capped_at_two_per_link_and_48_hours_apart(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_limit")
    await _link(wsa, await _contact(wsa, "Limit Name"), created_at=_ago(hours=30), tag="lim")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_limit")})
    await _approve_with_review(wsa, "payment_recovery")
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        play = await engine.play_row(db, tenant.id, "payment_recovery")
        assert (await engine.run_batch(db, tenant, play, FROZEN_NOW))["sent"] == 1
        await db.commit()
    async with await db_session() as db:  # 1 hour later: the 72h gap and the 48h spacing both block it
        tenant = await db.get(Tenant, await _tid(wsa))
        play = await engine.play_row(db, tenant.id, "payment_recovery")
        assert (await engine.run_batch(db, tenant, play, FROZEN_NOW + timedelta(hours=1)))["sent"] == 0
        await db.commit()
    async with await db_session() as db:  # 73 hours later (past the 72h contact gap, 11:00 local Monday): second reminder allowed
        tenant = await db.get(Tenant, await _tid(wsa))
        play = await engine.play_row(db, tenant.id, "payment_recovery")
        assert (await engine.run_batch(db, tenant, play, FROZEN_NOW + timedelta(hours=73)))["sent"] == 1
        await db.commit()
    async with await db_session() as db:  # third reminder is never sent
        tenant = await db.get(Tenant, await _tid(wsa))
        play = await engine.play_row(db, tenant.id, "payment_recovery")
        assert (await engine.run_batch(db, tenant, play, FROZEN_NOW + timedelta(hours=200)))["sent"] == 0
        await db.commit()
    assert len(meta.sent) == 2


# ---- number quality and the pause-all switch ----------------------------------------------------------------------------------

async def test_red_number_quality_pauses_everything_and_yellow_halves_caps(wsa, frozen_clock):
    await _premium(wsa)
    await _set_quality(wsa, "YELLOW")
    r = await wsa.get("/revenue-autopilot/overview")
    pr = next(p for p in r.json()["plays"] if p["key"] == "payment_recovery")
    assert pr["daily_cap"] == 50 and pr["effective_daily_cap"] == 25
    await _set_quality(wsa, "RED")
    await _run_now(wsa)
    body = (await wsa.get("/revenue-autopilot/overview")).json()
    assert body["paused_all"] is True and body["paused_reason"] == "quality_red"


async def test_pause_all_switch_stops_sends_and_resume_restores_them(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_all")
    await _link(wsa, await _contact(wsa, "All Name"), created_at=_ago(hours=30), tag="all")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_all")})
    await _approve_with_review(wsa, "payment_recovery")
    assert (await wsa.post("/revenue-autopilot/pause-all", json={"paused": True})).json()["paused_all"] is True
    before = len(meta.sent)
    await _run_now(wsa)
    assert len(meta.sent) == before
    assert (await wsa.post("/revenue-autopilot/pause-all", json={"paused": False})).json()["paused_all"] is False
    await _run_now(wsa)
    assert len(meta.sent) == before + 1


# ---- compliance ------------------------------------------------------------------------------------------------------------------

async def test_opted_out_and_no_opt_in_contacts_are_never_messaged(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_opt")
    await _link(wsa, await _contact(wsa, "Opted Out Name", opted_out=True), created_at=_ago(hours=30), tag="oo")
    await _link(wsa, await _contact(wsa, "No Opt In Name", opt_in=None), created_at=_ago(hours=30), tag="ni")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_opt")})
    assert (await wsa.post("/revenue-autopilot/plays/payment_recovery/approve")).status_code == 200
    assert await _reviews(wsa) == []  # nobody eligible, so there is nothing to review yet
    await _run_now(wsa)
    assert meta.sent == []
    rows = await _sends(wsa, "payment_recovery")
    assert rows == []  # nothing is written for a play that has not started; the scan reports them as skipped instead
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        p = await engine.plan(db, tenant, "payment_recovery", await engine.play_row(db, tenant.id, "payment_recovery"), FROZEN_NOW, use_caps=False)
    # the opted-out contact is not even a candidate (the audience excludes opt-outs); the no-opt-in one is skipped by the rule
    assert p["eligible"] == 0 and p["skipped"] == {"no_opt_in": 1}


async def test_stop_from_a_contact_cancels_its_queued_sends(wsa, meta, frozen_clock):
    """Real STOP path: the contact sends STOP over the webhook, which opts them out and cancels queued autopilot sends."""
    phone = "919811119999"
    await wsa.inbound("hello", from_=phone)
    async with await db_session() as db:
        contact = (await db.execute(select(Contact).where(Contact.tenant_id == await _tid(wsa), Contact.phone == phone))).scalar_one()
        db.add(AutopilotSend(tenant_id=await _tid(wsa), play_key="win_back", contact_id=contact.id, ref_type="contact", ref_id=str(contact.id),
                             sent_at=FROZEN_NOW, outcome="queued", cost_estimate=80, recovered_amount=0))
        await db.commit()
        cid = contact.id
    await wsa.inbound("STOP", from_=phone)
    async with await db_session() as db:
        assert (await db.get(Contact, cid)).opted_out is True
    rows = [r for r in await _sends(wsa, "win_back") if r.contact_id == cid]
    assert rows[0].outcome == "skipped" and rows[0].skipped_reason == "stop_received"


async def test_lead_followup_uses_ai_inside_the_window_and_a_template_outside(wsa, meta, frozen_clock, monkeypatch):
    await _premium(wsa)
    await _template(wsa, "lead_offer", category="MARKETING", body="Hi {{1}}, {{2}}", status="approved")
    await wsa.put("/revenue-autopilot/plays/lead_followup", json={"template_id": await _tpl_id(wsa, "lead_offer"),
                                                                   "settings": {"quiet_hours": 1}})
    inside = await _contact(wsa, "Inside Window")
    await _conv(wsa, inside, last_inbound=_ago(hours=3), last_message=_ago(hours=2))
    outside = await _contact(wsa, "Outside Window")
    await _conv(wsa, outside, last_inbound=_ago(days=3), last_message=_ago(days=2))
    # the messaging layer checks the window against the real clock; pin it to the frozen clock for this test
    monkeypatch.setattr(messaging, "utcnow", lambda: FROZEN_NOW)
    monkeypatch.setattr(ai_agent, "connection", lambda t: ai_agent.AIConn("anthropic", "sk-test", True, "m"))

    async def complete(api_key, *, system, messages, model=None, max_tokens=700, provider="anthropic"):
        return json.dumps({"reply": "Still need help with that?", "handoff": False, "confidence": 0.9, "options": []})
    monkeypatch.setattr(ai_agent, "complete", complete)
    await _approve_with_review(wsa, "lead_followup")
    await _run_now(wsa)
    rows = await _sends(wsa, "lead_followup")
    modes = {r.contact_id: r.in_window for r in rows if r.outcome == "sent"}
    assert modes.get(inside) is True and modes.get(outside) is False
    texts = [m for m in meta.sent if m.get("type") == "text"]
    assert len(texts) == 1 and texts[0]["text"]["body"] == "Still need help with that?"


async def test_a_missing_template_blocks_each_candidate_with_a_reason(wsa, frozen_clock):
    await _premium(wsa)
    await _link(wsa, await _contact(wsa, "No Template"), created_at=_ago(hours=30), tag="nt")
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        play = await engine.ensure_play(db, tenant, "payment_recovery")
        p = await engine.plan(db, tenant, "payment_recovery", play, FROZEN_NOW, use_caps=True)
        await db.commit()
    assert p["eligible"] == 0 and p["skipped"] == {"no_template": 1}


# ---- attribution and results ---------------------------------------------------------------------------------------------------

async def test_a_link_paid_within_7_days_of_a_reminder_is_recovered(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_attr")
    c = await _contact(wsa, "Attr Name")
    link_id = await _link(wsa, c, created_at=_ago(hours=30), amount=120000, tag="attr")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_attr")})
    await _approve_with_review(wsa, "payment_recovery")
    await _run_now(wsa)
    async with await db_session() as db:
        link = await db.get(PaymentLink, link_id)
        link.status, link.paid_at = "paid", FROZEN_NOW + timedelta(days=2)
        await db.commit()
    await _run_now(wsa)
    rows = await _sends(wsa, "payment_recovery")
    assert rows[0].outcome == "paid" and rows[0].recovered_amount == 120000


async def test_a_payment_after_the_window_is_not_attributed(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_late")
    c = await _contact(wsa, "Late Name")
    link_id = await _link(wsa, c, created_at=_ago(hours=30), amount=50000, tag="late")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_late")})
    await _approve_with_review(wsa, "payment_recovery")
    await _run_now(wsa)
    async with await db_session() as db:
        link = await db.get(PaymentLink, link_id)
        link.status, link.paid_at = "paid", FROZEN_NOW + timedelta(days=8)
        await db.commit()
        tenant = await db.get(Tenant, await _tid(wsa))
        await engine.attribute(db, tenant, FROZEN_NOW + timedelta(days=9))
        await db.commit()
    rows = await _sends(wsa, "payment_recovery")
    assert rows[0].recovered_amount == 0 and rows[0].outcome != "paid"


async def test_roi_has_the_autopilot_section_only_for_the_feature(wsa, frozen_clock):
    await _premium(wsa)
    r = await wsa.get("/analytics/roi")
    assert r.status_code == 200, r.text
    assert "autopilot" in r.json() and len(r.json()["autopilot"]["by_play"]) == 4
    await set_plan(wsa, "pro")
    r2 = await wsa.get("/analytics/roi")
    assert r2.status_code == 200 and "autopilot" not in r2.json()


async def test_overview_on_the_table_matches_the_scan(wsa, frozen_clock):
    await _premium(wsa)
    await _link(wsa, await _contact(wsa, "Scan One"), created_at=_ago(hours=30), amount=100000, tag="s1")
    await _link(wsa, await _contact(wsa, "Scan Two"), created_at=_ago(hours=30), amount=25000, tag="s2")
    await _link(wsa, await _contact(wsa, "Scan Young"), created_at=_ago(hours=1), amount=999900, tag="s3")  # too young
    body = (await wsa.get("/revenue-autopilot/overview")).json()
    pr = next(p for p in body["plays"] if p["key"] == "payment_recovery")
    assert pr["audience"]["eligible"] == 2
    assert pr["audience"]["estimate_paise"] == 125000 and pr["audience"]["estimate_kind"] == "exact"
    assert body["on_the_table"]["total_paise"] >= 125000


async def test_scan_is_written_at_most_every_six_hours(wsa, frozen_clock):
    await _premium(wsa)
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        first = await engine.run_tenant(tenant.id)
        second = await engine.run_tenant(tenant.id, FROZEN_NOW + timedelta(hours=2))
        third = await engine.run_tenant(tenant.id, FROZEN_NOW + timedelta(hours=7))
    assert first["scanned"] is True and second["scanned"] is False and third["scanned"] is True
    async with await db_session() as db:
        n = len((await db.execute(select(AutopilotSnapshot).where(AutopilotSnapshot.tenant_id == await _tid(wsa)))).scalars().all())
    assert n == 2


# ---- wiring and schema ----------------------------------------------------------------------------------------------------------

async def test_scheduler_tick_runs_the_autopilot_job(wsa, frozen_clock):
    from app.services import scheduler
    await _premium(wsa)
    stats = await scheduler.tick()
    assert "revenue_autopilot" in stats


def test_migration_0016_is_the_single_head():
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    script = ScriptDirectory.from_config(Config(str(root / "alembic.ini")))
    # Phase 3C moved the head to 0017 (its down_revision is 0016). The 0016 check stays: it still proves 0016 chains from 0015.
    assert script.get_heads() == ["0017"]
    assert script.get_revision("0017").down_revision == "0016"
    assert script.get_revision("0016").down_revision == "0015"




# ---- Phase 3B, Part 0: 3A follow-ups ------------------------------------------------------------------------------------------------

async def test_lead_followup_default_quiet_period_is_4_hours(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "lead_default", category="MARKETING", body="Hi {{1}}, {{2}}", status="approved")
    await wsa.put("/revenue-autopilot/plays/lead_followup", json={"template_id": await _tpl_id(wsa, "lead_default")})
    too_soon = await _contact(wsa, "Three Hours")
    await _conv(wsa, too_soon, last_inbound=_ago(hours=4), last_message=_ago(hours=3))
    quiet_enough = await _contact(wsa, "Five Hours")
    await _conv(wsa, quiet_enough, last_inbound=_ago(hours=6), last_message=_ago(hours=5))
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        play = await engine.play_row(db, tenant.id, "lead_followup")
        p = await engine.plan(db, tenant, "lead_followup", play, FROZEN_NOW, use_caps=False)
    assert {i.cand.contact.id for i in p["items"] if i.action == "send"} == {quiet_enough}


async def test_lead_second_follow_up_is_the_template_once_the_window_has_closed(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "lead_second", category="MARKETING", body="Hi {{1}}, {{2}}", status="approved")
    await wsa.put("/revenue-autopilot/plays/lead_followup", json={"template_id": await _tpl_id(wsa, "lead_second")})
    cid = await _contact(wsa, "Second Follow Up")
    inbound = FROZEN_NOW - timedelta(hours=80)
    await _conv(wsa, cid, last_inbound=inbound, last_message=inbound + timedelta(hours=1))
    async with await db_session() as db:  # the AI follow-up that went out one hour after the customer's message
        tenant = await db.get(Tenant, await _tid(wsa))
        play = await engine.ensure_play(db, tenant, "lead_followup")
        db.add(AutopilotSend(tenant_id=tenant.id, play_key="lead_followup", contact_id=cid, ref_type="contact", ref_id=str(cid),
                             authorization_id=play.id, in_window=True, cost_estimate=0, sent_at=inbound + timedelta(hours=1), outcome="sent"))
        await db.commit()
        # 5 hours after the customer's message the 72-hour contact gap (from the first follow-up) still holds the contact back
        early = await engine.plan(db, tenant, "lead_followup", play, inbound + timedelta(hours=5), use_caps=False)
        late = await engine.plan(db, tenant, "lead_followup", play, FROZEN_NOW, use_caps=False)
    gap_item = [i for i in early["items"] if i.cand.contact.id == cid][0]
    assert gap_item.action == "skip" and gap_item.reason == "contact_gap"
    item = [i for i in late["items"] if i.cand.contact.id == cid][0]
    assert item.action == "send" and item.mode == "template"  # window closed: the marketing template, never free text


def test_followed_since_inbound_only_counts_follow_ups_after_the_last_message():
    class C:
        last_inbound_at = FROZEN_NOW - timedelta(hours=2)
    assert engine._followed_since_inbound([FROZEN_NOW - timedelta(hours=1)], C) is True
    assert engine._followed_since_inbound([FROZEN_NOW - timedelta(hours=3)], C) is False
    assert engine._followed_since_inbound([], C) is False
    assert engine._followed_since_inbound([FROZEN_NOW], None) is False


async def test_a_review_decided_while_paused_stays_pending_and_shows_again(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_pending")
    await _link(wsa, await _contact(wsa, "Pending Name"), created_at=_ago(hours=30), tag="pp")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_pending")})
    assert (await wsa.post("/revenue-autopilot/plays/payment_recovery/approve")).status_code == 200
    reviews = [x for x in await _reviews(wsa) if x.args.get("play_key") == "payment_recovery"]
    assert len(reviews) == 1
    rid = reviews[0].id
    assert (await wsa.post("/revenue-autopilot/pause-all", json={"paused": True, "reason": "owner"})).status_code == 200
    assert (await wsa.post(f"/revenue-autopilot/reviews/{rid}/approve")).status_code == 409
    assert (await wsa.post(f"/revenue-autopilot/reviews/{rid}/reject")).status_code == 409
    await _run_now(wsa)
    async with await db_session() as db:
        assert (await db.get(AiPendingAction, rid)).status == "pending"  # not failed, not rejected, not executed
    assert meta.sent == []
    plays = {p["key"]: p for p in (await wsa.get("/revenue-autopilot/overview")).json()["plays"]}
    assert plays["payment_recovery"]["review_approval_id"] == str(rid)
    assert (await wsa.post("/revenue-autopilot/pause-all", json={"paused": False, "reason": "owner"})).status_code == 200
    plays = {p["key"]: p for p in (await wsa.get("/revenue-autopilot/overview")).json()["plays"]}
    assert plays["payment_recovery"]["review_approval_id"] == str(rid)  # the same review is shown again
    assert (await wsa.post(f"/revenue-autopilot/reviews/{rid}/approve")).status_code == 200
    await _run_now(wsa)
    assert len(meta.sent) == 1


async def test_a_review_created_while_paused_is_pending_until_unpaused(wsa, meta, frozen_clock):
    await _premium(wsa)
    await _template(wsa, "pay_created_paused")
    await _link(wsa, await _contact(wsa, "Paused Create"), created_at=_ago(hours=30), tag="pc")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_created_paused")})
    assert (await wsa.post("/revenue-autopilot/pause-all", json={"paused": True, "reason": "owner"})).status_code == 200
    assert (await wsa.post("/revenue-autopilot/plays/payment_recovery/approve")).status_code == 200
    reviews = [x for x in await _reviews(wsa) if x.args.get("play_key") == "payment_recovery"]
    assert len(reviews) == 1 and reviews[0].status == "pending"
    await _run_now(wsa)
    assert meta.sent == []
    plays = {p["key"]: p for p in (await wsa.get("/revenue-autopilot/overview")).json()["plays"]}
    assert plays["payment_recovery"]["review_approval_id"] == str(reviews[0].id)


async def test_approving_a_pending_run_play_that_sends_does_not_break(wsa, meta, frozen_clock):
    """Regression for core.approve: a handler that commits (run_play sends) must not expire the row that approve() reads next.
    Without the fix in core.approve, this raises MissingGreenlet (the 500 seen in browser QA)."""
    await _premium(wsa)
    await _template(wsa, "pay_reg")
    await _link(wsa, await _contact(wsa, "Regression Name"), created_at=_ago(hours=30), tag="rg")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_reg")})
    await _approve_with_review(wsa, "payment_recovery")  # active, first batch approved, nothing sent yet
    assert meta.sent == []
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        r = await execute(db, tenant, Actor("system"), "run_play", {"play_key": "payment_recovery"}, force_approval=True)
        await db.commit()
        approval_id = r.approval_id
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        res = await approve_tool(db, tenant, approval_id, Actor("user", uuid.UUID(wsa.user_id), "owner"))
    assert res.ok, res.message
    assert len(meta.sent) == 1


async def test_approving_a_run_play_review_that_is_refused_does_not_break(wsa, meta, frozen_clock):
    """Regression for core.approve. A run_play handler that is refused raises ToolError; the executor then rolls back, which
    expires every loaded row. core.approve must not read the expired row afterwards. Without the fix this raises
    MissingGreenlet (the 500 seen in browser QA)."""
    await _premium(wsa)
    await _template(wsa, "pay_refused")
    await _link(wsa, await _contact(wsa, "Refused Name"), created_at=_ago(hours=30), tag="rf")
    await wsa.put("/revenue-autopilot/plays/payment_recovery", json={"template_id": await _tpl_id(wsa, "pay_refused")})
    await _approve_with_review(wsa, "payment_recovery")  # active, first batch approved
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        r = await execute(db, tenant, Actor("system"), "run_play", {"play_key": "payment_recovery"}, force_approval=True)
        await db.commit()
        approval_id = r.approval_id
    async with await db_session() as db:  # the owner pauses the play after the review was made
        tenant = await db.get(Tenant, await _tid(wsa))
        await engine.pause_play(db, tenant, "payment_recovery")
        await db.commit()
    async with await db_session() as db:
        tenant = await db.get(Tenant, await _tid(wsa))
        res = await approve_tool(db, tenant, approval_id, Actor("user", uuid.UUID(wsa.user_id), "owner"))
    assert res.ok is False  # refused, reported as a result, not raised as a server error
    assert meta.sent == []
    async with await db_session() as db:
        assert (await db.get(AiPendingAction, approval_id)).status == "failed"
