"""Phase 1 (Pro/Premium): the owner's daily briefing on WhatsApp, and the ROI report.

Gating is always by feature key. Briefings go out only through the platform's WhatsApp number as one approved template, and nothing
in this phase imports the email module. Times below are fixed so the scheduler logic is deterministic: 18 Dec 2026 10:00 in India
(04:30 UTC) is past the default 08:00 send hour, and the report covers 17 Dec.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.models.billing import PaymentLink
from app.models.broadcast import Broadcast, BroadcastRecipient
from app.models.contact import Contact
from app.models.conversation import Conversation, Message
from app.models.pipeline import Deal
from app.models.tenant import Tenant
from app.services import briefing, roi
from tests.conftest import APP_SECRET, db_session, sign
from tests.test_plans_admin import set_plan  # noqa: F401 (helper import)

NOW = datetime(2026, 12, 18, 4, 30, tzinfo=timezone.utc)  # 10:00 in Asia/Kolkata
OWNER_PHONE = "+91 98765 43210"
OWNER_DIGITS = "919876543210"
PLATFORM_ID = "PLAT123"
ROOT = Path(__file__).resolve().parents[1]


def live_now() -> datetime:
    """Today at 10:00 in Asia/Kolkata, in UTC. The notice is shown for today and yesterday by the real clock, so tests that check it need a real "today"."""
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Asia/Kolkata")).replace(hour=10, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def utc(day: int, hour: int, minute: int = 0, month: int = 12) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=timezone.utc)


@pytest.fixture
def platform(monkeypatch, meta):
    """The platform sender is configured and the template is approved. Tests undo these changes automatically."""
    s = get_settings()
    monkeypatch.setattr(s, "platform_wa_phone_number_id", PLATFORM_ID)
    monkeypatch.setattr(s, "platform_wa_access_token", meta.token)
    monkeypatch.setattr(s, "platform_briefing_template_approved", True)
    return s


async def _briefing_on(ws, *, hour: int = 8, phone: str = OWNER_PHONE, opt_in: bool = True, enabled: bool = True) -> dict:
    r = await ws.put("/briefing/settings", json={"enabled": enabled, "send_hour": hour, "owner_phone": phone, "owner_name": "Owner Sharma", "owner_opt_in": opt_in})
    assert r.status_code == 200, r.text
    return r.json()


async def _tenant_settings(ws) -> dict:
    async with await db_session() as db:
        return dict((await db.get(Tenant, uuid.UUID(ws.tenant_id))).settings.get("owner_briefing") or {})


async def _run(ws, now: datetime = NOW) -> int:
    """One scheduler pass for this workspace only (send_due would also visit workspaces left over from other tests). 1 if sent."""
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(ws.tenant_id))
        return 1 if await briefing.run_for_tenant(db, tenant, now=now) == "sent" else 0


def _template_sends(meta) -> list[dict]:
    return [m for m in meta.sent if (m.get("type") == "template")]


# ---- seeding ---------------------------------------------------------------------------------------------------------------

async def _contact(db, t, name: str, phone: str, *, created: datetime, lead_score: str | None = None, scored: datetime | None = None) -> Contact:
    c = Contact(tenant_id=t, name=name, phone=phone, tags=[], custom_fields={}, ad_attribution={}, opted_out=False, source="whatsapp",
                created_at=created, lead_score=lead_score, lead_scored_at=scored)
    db.add(c)
    await db.flush()
    return c


async def _conv(db, t, account_id, contact: Contact, *, last_inbound: datetime | None) -> Conversation:
    cv = Conversation(tenant_id=t, account_id=account_id, contact_id=contact.id, status="open", inbox_status="bot", labels=[], unread_count=0,
                      last_inbound_at=last_inbound)
    db.add(cv)
    await db.flush()
    return cv


async def _msg(db, t, cv: Conversation, direction: str, at: datetime, *, sender: str = "contact", status: str = "sent") -> None:
    db.add(Message(tenant_id=t, conversation_id=cv.id, direction=direction, type="text", body="hi", status=status, sender_type=sender,
                   created_at=at, payload={}, is_internal=False))


async def seed_report_data(ws, wsa_account_id: str) -> None:
    """Fixed data for the range 10–12 Dec 2026 (UTC times used below are inside that range in India too)."""
    t = uuid.UUID(ws.tenant_id)
    acct = uuid.UUID(wsa_account_id)
    stages = (await ws.get("/pipeline/stages")).json()
    async with await db_session() as db:
        c1 = await _contact(db, t, "Asha", "919811110001", created=utc(11, 6))
        c2 = await _contact(db, t, "Ravi", "919811110002", created=utc(11, 6))
        c3 = await _contact(db, t, "Meena", "919811110003", created=utc(11, 6), lead_score="hot", scored=utc(11, 7))
        cv1 = await _conv(db, t, acct, c1, last_inbound=utc(11, 6))
        cv2 = await _conv(db, t, acct, c2, last_inbound=utc(11, 9))
        await _msg(db, t, cv1, "in", utc(11, 6))
        await _msg(db, t, cv1, "out", utc(11, 6, 1), sender="ai")
        await _msg(db, t, cv1, "out", utc(11, 6, 2), sender="ai")
        await _msg(db, t, cv1, "out", utc(11, 7), sender="agent")
        await _msg(db, t, cv2, "in", utc(11, 9))
        await _msg(db, t, cv2, "out", utc(11, 9, 1), sender="ai")
        await _msg(db, t, cv2, "out", utc(11, 9, 2), sender="ai")
        db.add(Deal(tenant_id=t, stage_id=uuid.UUID(stages[0]["id"]), title="Asha order", value=50000, status="won", closed_at=utc(11, 12),
                    created_at=utc(11, 6), source="whatsapp", currency="INR"))
        bc = Broadcast(tenant_id=t, name="Diwali offer", status="completed", total_recipients=3, sent=3, delivered=2, read=1, replied=1, failed=0,
                       created_at=utc(11, 5), completed_at=utc(11, 8))
        db.add(bc)
        await db.flush()
        for phone, sent, delivered, read in (("919811110001", utc(11, 6, 10), utc(11, 6, 11), utc(11, 6, 20)),
                                             ("919811110002", utc(11, 6, 10), utc(11, 6, 12), None),
                                             ("919811110003", utc(11, 6, 10), None, None)):
            db.add(BroadcastRecipient(tenant_id=t, broadcast_id=bc.id, phone=phone, status="sent", sent_at=sent, delivered_at=delivered, read_at=read))
        db.add(PaymentLink(tenant_id=t, razorpay_link_id="plink_1", reference_id="lfg_1", short_url="https://rzp.io/1", amount=29900, status="paid",
                           created_at=utc(11, 9), paid_at=utc(11, 10), source="broadcast", broadcast_id=bc.id))
        db.add(PaymentLink(tenant_id=t, razorpay_link_id="plink_2", reference_id="lfg_2", short_url="https://rzp.io/2", amount=10000, status="paid",
                           created_at=utc(11, 10, 30), paid_at=utc(11, 11), source=None))
        db.add(PaymentLink(tenant_id=t, razorpay_link_id="plink_3", reference_id="lfg_3", short_url="https://rzp.io/3", amount=5000, status="created",
                           created_at=utc(11, 12), source="manual"))
        await db.commit()


async def _report(ws, start: str = "2026-12-10", end: str = "2026-12-12") -> dict:
    r = await ws.get(f"/analytics/roi?from={start}&to={end}")
    assert r.status_code == 200, r.text
    return r.json()


# ---- gating ----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("plan", ["starter", "growth"])
async def test_new_routes_are_402_on_starter_and_growth(ws, plan):
    await set_plan(ws, plan)
    assert (await ws.get("/analytics/roi")).status_code == 402
    assert (await ws.get("/analytics/roi/settings")).status_code == 402
    assert (await ws.get("/briefing/settings")).status_code == 402
    r = await ws.put("/briefing/settings", json={"enabled": False, "owner_opt_in": False})
    assert r.status_code == 402
    assert r.json()["detail"]["feature"] in {"owner_briefing", "roi_dashboard"}


@pytest.mark.parametrize("plan", ["pro", "premium"])
async def test_new_routes_are_open_on_pro_and_premium(ws, plan):
    await set_plan(ws, plan)
    assert (await ws.get("/analytics/roi")).status_code == 200
    assert (await ws.get("/analytics/roi/settings")).status_code == 200
    assert (await ws.get("/briefing/settings")).status_code == 200


async def test_briefing_for_a_plan_without_the_feature_never_sends(ws, platform, meta):
    await set_plan(ws, "pro")
    await _briefing_on(ws)
    await set_plan(ws, "starter")  # the owner's settings are still stored, but the plan no longer includes the feature
    assert await _run(ws) == 0
    assert _template_sends(meta) == []
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(ws.tenant_id))
        assert await briefing.run_for_tenant(db, tenant, now=NOW) == "no_feature"


# ---- opt-in ----------------------------------------------------------------------------------------------------------------

async def test_briefing_cannot_be_enabled_without_owner_opt_in(ws):
    await set_plan(ws, "pro")
    r = await ws.put("/briefing/settings", json={"enabled": True, "owner_phone": OWNER_PHONE, "owner_opt_in": False})
    assert r.status_code == 422
    body = (await ws.get("/briefing/settings")).json()
    assert body["enabled"] is False and body["opted_in"] is False


async def test_opt_in_records_the_number_and_time(ws):
    await set_plan(ws, "pro")
    body = await _briefing_on(ws)
    assert body["enabled"] is True and body["opted_in"] is True
    assert body["owner_phone"] == OWNER_DIGITS
    assert body["opted_in_at"]


async def test_changing_the_owner_number_needs_a_fresh_opt_in(ws):
    await set_plan(ws, "pro")
    await _briefing_on(ws)
    r = await ws.put("/briefing/settings", json={"enabled": True, "owner_phone": "+91 99999 00000", "owner_opt_in": False})
    assert r.status_code == 422


async def test_nothing_is_sent_when_the_owner_has_not_opted_in(ws, platform, meta):
    await set_plan(ws, "pro")
    await ws.put("/briefing/settings", json={"enabled": False, "send_hour": 8, "owner_phone": OWNER_PHONE, "owner_opt_in": False})
    assert await _run(ws) == 0
    assert _template_sends(meta) == []


# ---- sending, idempotency, platform sender, retry ----------------------------------------------------------------------------

async def test_sends_one_template_from_the_platform_number_and_only_once_a_day(ws, platform, meta):
    await set_plan(ws, "pro")
    await _briefing_on(ws)
    assert await _run(ws) == 1
    sends = _template_sends(meta)
    assert len(sends) == 1
    send = sends[0]
    assert send["phone_number_id"] == PLATFORM_ID
    assert send["to"] == OWNER_DIGITS
    assert send["template"]["name"] == "daily_business_summary"
    params = send["template"]["components"][0]["parameters"]
    assert len(params) == 7  # the approved template has seven body variables
    assert all(p["type"] == "text" and p["text"].strip() for p in params)
    # Same local day: nothing more goes out, even on later passes.
    assert await _run(ws, NOW + timedelta(hours=2)) == 0
    assert await _run(ws, NOW + timedelta(hours=8)) == 0
    assert len(_template_sends(meta)) == 1
    st = await _tenant_settings(ws)
    assert st["status"] == "sent" and st["attempts"] == 1 and st["date"] == "2026-12-18"


async def test_nothing_is_sent_before_the_send_hour(ws, platform, meta):
    await set_plan(ws, "pro")
    await _briefing_on(ws, hour=12)  # it is 10:00 in India at NOW
    assert await _run(ws) == 0
    assert _template_sends(meta) == []
    assert await _run(ws, NOW + timedelta(hours=2)) == 1  # 12:00 in India


async def test_missing_platform_sender_shows_a_notice_and_uses_no_other_channel(ws, monkeypatch, meta):
    live = live_now()
    await set_plan(ws, "pro")
    await _briefing_on(ws)
    monkeypatch.setattr(get_settings(), "platform_wa_phone_number_id", "")
    assert await _run(ws, live) == 0
    assert _template_sends(meta) == []
    st = await _tenant_settings(ws)
    assert st["status"] == "failed" and "platform WhatsApp sender" in st["reason"]
    notes = (await ws.get("/notifications")).json()["items"]
    item = next(i for i in notes if i["title"] == "Daily briefing could not be sent")
    assert "platform WhatsApp sender" in item["detail"]


async def test_unapproved_template_does_not_send(ws, platform, monkeypatch, meta):
    await set_plan(ws, "pro")
    await _briefing_on(ws)
    monkeypatch.setattr(get_settings(), "platform_briefing_template_approved", False)
    assert await _run(ws) == 0
    assert _template_sends(meta) == []
    assert "isn't approved" in (await _tenant_settings(ws))["reason"]


async def test_failed_send_gets_one_same_day_retry_then_stops(ws, platform, meta):
    live = live_now()
    await set_plan(ws, "pro")
    await _briefing_on(ws)
    for _ in range(3):
        meta.fail_next(400, 131047, "Re-engagement message")
    assert await _run(ws, live) == 0  # attempt 1 fails
    assert await _run(ws, live + timedelta(minutes=31)) == 0  # attempt 2 (the one retry) fails
    assert await _run(ws, live + timedelta(hours=2)) == 0  # no third attempt that day
    assert len([c for c in meta.calls if c["path"].endswith("/messages")]) == 2
    st = await _tenant_settings(ws)
    assert st["status"] == "failed" and st["attempts"] == 2 and "refused" in st["reason"]
    notes = (await ws.get("/notifications")).json()["items"]
    assert any(i["title"] == "Daily briefing could not be sent" for i in notes)


async def test_retry_waits_thirty_minutes_after_the_failed_attempt(ws, platform, meta):
    await set_plan(ws, "pro")
    await _briefing_on(ws)
    meta.fail_next(400, 131047)
    assert await _run(ws) == 0  # attempt 1 fails at NOW
    async with await db_session() as db:
        tenant = await db.get(Tenant, uuid.UUID(ws.tenant_id))
        assert await briefing.run_for_tenant(db, tenant, now=NOW + timedelta(minutes=29)) == "retry_wait"
    assert len([c for c in meta.calls if c["path"].endswith("/messages")]) == 1  # nothing was sent during the wait
    assert await _run(ws, NOW + timedelta(minutes=30)) == 1  # the retry goes out once the gap has passed
    assert len([c for c in meta.calls if c["path"].endswith("/messages")]) == 2


async def test_retry_that_succeeds_is_not_sent_again(ws, platform, meta):
    await set_plan(ws, "pro")
    await _briefing_on(ws)
    meta.fail_next(400, 131047, "Re-engagement message")
    assert await _run(ws) == 0
    assert await _run(ws, NOW + timedelta(minutes=31)) == 1
    assert await _run(ws, NOW + timedelta(hours=3)) == 0
    assert len(_template_sends(meta)) == 1
    notes = (await ws.get("/notifications")).json()["items"]
    assert not any(i["title"] == "Daily briefing could not be sent" for i in notes)


async def test_next_day_starts_fresh(ws, platform, meta):
    await set_plan(ws, "pro")
    await _briefing_on(ws)
    meta.fail_next(400, 131047)
    meta.fail_next(400, 131047)
    await _run(ws)
    await _run(ws, NOW + timedelta(minutes=31))
    assert await _run(ws, NOW + timedelta(days=1)) == 1
    assert len(_template_sends(meta)) == 1


def test_template_body_has_seven_variables_and_each_value_is_one_line():
    import re
    assert sorted(set(int(n) for n in re.findall(r"\{\{(\d+)\}\}", briefing.TEMPLATE_BODY))) == list(range(1, 8))
    assert briefing.TEMPLATE_BODY.startswith("Good morning {{1}}, here is your TalkForGrow summary for {{2}}.")
    assert briefing.BRIEFING_RETRY_AFTER_MINUTES == 30


async def test_briefing_content_is_yesterdays_numbers_and_who_is_waiting(ws, wsa, platform, meta):
    await set_plan(ws, "pro")
    async with await db_session() as db:
        t, acct = uuid.UUID(ws.tenant_id), uuid.UUID(wsa.account["id"])
        cust = await _contact(db, t, "Priya", "919811120001", created=utc(17, 6))
        cv = await _conv(db, t, acct, cust, last_inbound=utc(17, 6))
        await _msg(db, t, cv, "in", utc(17, 6))
        await _msg(db, t, cv, "out", utc(17, 6, 1), sender="ai")
        waiting = await _contact(db, t, "Karan", "919811120002", created=utc(17, 20))
        wcv = await _conv(db, t, acct, waiting, last_inbound=utc(17, 20))  # inside the 24h window, unanswered
        await _msg(db, t, wcv, "in", utc(17, 20))
        await db.commit()
    await _briefing_on(ws)
    assert await _run(ws) == 1
    values = [p["text"] for p in _template_sends(meta)[0]["template"]["components"][0]["parameters"]]
    assert values[0] == "Owner"
    assert values[1] == "17 Dec 2026"
    assert values[2].startswith("1 chats, ")  # yesterday: one chat, the AI replied once
    assert values[3] == "AI 1, team 0"
    assert values[4:6] == ["0 sent, 0 delivered, 0 read", "0 links sent, 0 paid, ₹0 collected"]
    assert all("\n" not in v and v.strip() for v in values)
    assert values[6] == "Karan"  # the waiting customer, not Priya who got an answer


async def test_stop_from_the_owner_switches_the_briefing_off(ws, platform, meta):
    await set_plan(ws, "pro")
    await _briefing_on(ws)
    async with await db_session() as db:
        assert await briefing.handle_owner_reply(db, OWNER_DIGITS, " stop ") >= 1
        assert await briefing.handle_owner_reply(db, OWNER_DIGITS, "hello") == 0
    st = await _tenant_settings(ws)
    assert st["enabled"] is False and st["opted_out_at"] and st.get("opt_in_at") is None
    assert await _run(ws) == 0
    assert _template_sends(meta) == []
    # Turning it back on needs a fresh opt-in.
    r = await ws.put("/briefing/settings", json={"enabled": True, "owner_phone": OWNER_PHONE, "owner_opt_in": False})
    assert r.status_code == 422


async def test_phase1_code_never_uses_email():
    """Static check: the briefing, the ROI service and the routes don't touch the email module or any email provider."""
    banned = ("mailer", "resend", "smtplib", "send_email")
    for rel in ("app/services/briefing.py", "app/services/roi.py", "app/api/growth.py"):
        text = (ROOT / rel).read_text(encoding="utf-8").lower()
        for word in banned:
            assert word not in text, f"{rel} mentions {word}"


# ---- ROI -------------------------------------------------------------------------------------------------------------------

async def test_roi_numbers_on_seeded_data(ws, wsa):
    await set_plan(ws, "pro")
    await seed_report_data(ws, wsa.account["id"])
    assert (await ws.put("/analytics/roi/settings", json={"minutes_per_reply": 30})).status_code == 200
    r = await _report(ws)
    assert [f["count"] for f in r["funnel"]] == [2, 3, 1, 1, 2]  # conversations, leads, deals created, deals won, payments paid
    assert r["conversations"] == 2 and r["leads"] == 3 and r["hot_leads"] == 1
    rev = r["revenue"]
    assert rev["collected"] == 39900 and rev["links_created"] == 3 and rev["links_paid"] == 2
    sources = {s["source"]: (s["count"], s["amount"]) for s in rev["by_source"]}
    assert sources == {"broadcast": (1, 29900), "unattributed": (1, 10000)}
    ai = r["ai_impact"]
    assert ai["ai_replies"] == 4 and ai["team_replies"] == 1 and ai["conversations_handed_to_team"] == 1
    assert ai["handoff_rate"] == 50.0
    assert ai["minutes_per_reply"] == 30 and ai["hours_saved_estimate"] == 2.0  # 4 AI replies x 30 min
    assert r["broadcasts"] == {"sent": 3, "delivered": 2, "read": 1}
    [row] = r["broadcast_results"]
    assert row["name"] == "Diwali offer" and row["read"] == 1 and row["replied"] == 1
    assert row["links_paid"] == 1 and row["paid_amount"] == 29900
    assert r["estimates"] == ["hours_saved_estimate"]


async def test_roi_default_minutes_per_reply_is_two(ws):
    await set_plan(ws, "pro")
    assert (await ws.get("/analytics/roi/settings")).json()["minutes_per_reply"] == 2


async def test_roi_is_isolated_per_tenant(app_client, meta):
    """Two workspaces each seed their own data: neither sees the other's numbers."""
    from tests.conftest import Workspace
    a_raw = await app_client.post("/api/auth/register", json={"company_name": "Iso A", "full_name": "A", "email": f"iso-a-{uuid.uuid4().hex[:6]}@example.com", "password": "Str0ng!Passw0rd#42"})
    b_raw = await app_client.post("/api/auth/register", json={"company_name": "Iso B", "full_name": "B", "email": f"iso-b-{uuid.uuid4().hex[:6]}@example.com", "password": "Str0ng!Passw0rd#42"})
    a, b = Workspace(app_client, a_raw.json()), Workspace(app_client, b_raw.json())
    await set_plan(a, "pro")
    await set_plan(b, "pro")
    await a.connect(meta)
    await b.connect(meta)
    await seed_report_data(a, a.account["id"])
    async with await db_session() as db:  # B gets one lone conversation only
        t, acct = uuid.UUID(b.tenant_id), uuid.UUID(b.account["id"])
        c = await _contact(db, t, "Lone", "919811130001", created=utc(11, 6))
        cv = await _conv(db, t, acct, c, last_inbound=utc(11, 6))
        await _msg(db, t, cv, "in", utc(11, 6))
        await db.commit()
    ra, rb = await _report(a), await _report(b)
    assert ra["conversations"] == 2 and ra["revenue"]["collected"] == 39900
    assert rb["conversations"] == 1 and rb["revenue"]["collected"] == 0 and rb["broadcast_results"] == []
    assert ra["leads"] == 3 and rb["leads"] == 1


async def test_roi_rejects_bad_ranges_and_settings(ws):
    await set_plan(ws, "pro")
    assert (await ws.get("/analytics/roi?from=2026-12-12&to=2026-12-10")).status_code == 422
    assert (await ws.get("/analytics/roi?from=2025-01-01&to=2026-12-31")).status_code == 422
    assert (await ws.put("/analytics/roi/settings", json={"minutes_per_reply": 0.1})).status_code == 422
    assert (await ws.put("/analytics/roi/settings", json={"minutes_per_reply": 45})).status_code == 422
    assert (await ws.put("/analytics/roi/settings", json={"minutes_per_reply": 5})).status_code == 200


# ---- STOP on TalkForGrow's own number ----------------------------------------------------------------------------------------

def _platform_payload(phone_id: str, from_: str, body: str, wamid: str = "wamid.PLATFORM1") -> dict:
    return {"object": "whatsapp_business_account", "entry": [{"id": "WABA-PLATFORM", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "metadata": {"display_phone_number": "919000000000", "phone_number_id": phone_id},
        "contacts": [{"profile": {"name": "Owner"}, "wa_id": from_}],
        "messages": [{"from": from_, "id": wamid, "timestamp": "1767000000", "type": "text", "text": {"body": body}}]}}]}]}


async def _post_platform(app_client, monkeypatch, payload: dict, *, signature: str | None = None):
    monkeypatch.setattr(get_settings(), "meta_app_secret", APP_SECRET)
    raw = json.dumps(payload).encode()
    return await app_client.post("/api/webhooks/whatsapp", content=raw,
                                 headers={"content-type": "application/json", "x-hub-signature-256": signature or sign(raw)})


@pytest.mark.parametrize("text", ["STOP", "stop", "Unsubscribe", "band karo!", "  Band   Karo "])
async def test_stop_variants_on_the_platform_number_opt_the_owner_out(ws, platform, app_client, monkeypatch, text):
    await set_plan(ws, "pro")
    await _briefing_on(ws)
    r = await _post_platform(app_client, monkeypatch, _platform_payload(PLATFORM_ID, OWNER_DIGITS, text))
    assert r.status_code == 200, r.text
    st = await _tenant_settings(ws)
    assert st["enabled"] is False and st["opted_out_at"]


async def test_other_messages_on_the_platform_number_do_nothing(ws, platform, app_client, monkeypatch):
    await set_plan(ws, "pro")
    await _briefing_on(ws)
    r = await _post_platform(app_client, monkeypatch, _platform_payload(PLATFORM_ID, OWNER_DIGITS, "hello there"))
    assert r.status_code == 200
    assert (await _tenant_settings(ws))["enabled"] is True


async def test_platform_messages_never_create_tenant_rows(ws, platform, app_client, monkeypatch):
    from sqlalchemy import func, select
    stranger = "919999900001"
    r = await _post_platform(app_client, monkeypatch, _platform_payload(PLATFORM_ID, stranger, "hi, is this a customer line?"))
    assert r.status_code == 200
    r = await _post_platform(app_client, monkeypatch, _platform_payload(PLATFORM_ID, stranger, "STOP"))  # STOP from a non-owner: still nothing
    assert r.status_code == 200
    async with await db_session() as db:
        assert (await db.execute(select(func.count()).select_from(Contact).where(Contact.phone == stranger))).scalar_one() == 0
        assert (await db.execute(select(func.count()).select_from(Conversation).join(Contact, Contact.id == Conversation.contact_id)
                                 .where(Contact.phone == stranger))).scalar_one() == 0
        assert (await db.execute(select(func.count()).select_from(Message).where(Message.wamid == "wamid.PLATFORM1"))).scalar_one() == 0


async def test_a_normal_tenant_number_is_unaffected_by_stop(wsa, platform, meta):
    await set_plan(wsa, "pro")
    await _briefing_on(wsa)
    r = await wsa.inbound("STOP", from_=OWNER_DIGITS)  # the same person messages the business's own number
    assert r.status_code == 200
    assert (await _tenant_settings(wsa))["enabled"] is True  # the briefing is not switched off by a tenant chat
    async with await db_session() as db:
        from sqlalchemy import func, select
        assert (await db.execute(select(func.count()).select_from(Conversation).join(Contact, Contact.id == Conversation.contact_id)
                                 .where(Conversation.tenant_id == uuid.UUID(wsa.tenant_id), Contact.phone == OWNER_DIGITS))).scalar_one() == 1


async def test_nothing_is_routed_when_the_platform_number_is_unset(ws, platform, app_client, monkeypatch):
    await set_plan(ws, "pro")
    await _briefing_on(ws)
    monkeypatch.setattr(get_settings(), "platform_wa_phone_number_id", "")
    r = await _post_platform(app_client, monkeypatch, _platform_payload(PLATFORM_ID, OWNER_DIGITS, "STOP"))
    assert r.status_code == 200
    assert (await _tenant_settings(ws))["enabled"] is True


async def test_platform_webhook_still_rejects_unsigned_requests(ws, platform, app_client, monkeypatch):
    await set_plan(ws, "pro")
    await _briefing_on(ws)
    r = await _post_platform(app_client, monkeypatch, _platform_payload(PLATFORM_ID, OWNER_DIGITS, "STOP"), signature="sha256=forged")
    assert r.status_code == 401
    assert (await _tenant_settings(ws))["enabled"] is True
