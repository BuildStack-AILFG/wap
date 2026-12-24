"""Snapshot of every existing plan's prices, quotas and features.

These values are the contract for Starter, Growth and the other existing plans: a Phase 0 change must not alter them. The only
allowed change is a NEW feature key that is explicitly False on an existing plan (see NEW_FEATURES_OFF below).
"""

from __future__ import annotations

from types import SimpleNamespace

from app.services.entitlements import features_of
from app.services.plan_catalog import PLANS

# The seven features that existed before Phase 0, as they are on each plan today.
ORIGINAL_FEATURES = {
    "free": {"ai_agent": False, "conversation_analytics": False, "campaign_reports": False, "sales_reports": False,
             "assignment_rules": False, "api_access": False, "integrations": False},
    "trial": {"ai_agent": True, "conversation_analytics": False, "campaign_reports": False, "sales_reports": False,
              "assignment_rules": False, "api_access": False, "integrations": False},
    "starter": {k: True for k in ("ai_agent", "conversation_analytics", "campaign_reports", "sales_reports", "assignment_rules", "api_access", "integrations")},
    "growth": {k: True for k in ("ai_agent", "conversation_analytics", "campaign_reports", "sales_reports", "assignment_rules", "api_access", "integrations")},
    "scale": {k: True for k in ("ai_agent", "conversation_analytics", "campaign_reports", "sales_reports", "assignment_rules", "api_access", "integrations")},
    "enterprise": {k: True for k in ("ai_agent", "conversation_analytics", "campaign_reports", "sales_reports", "assignment_rules", "api_access", "integrations")},
}

# Feature keys added in Phase 0. Each must be explicitly False on every existing plan.
NEW_FEATURES_OFF = ("copilot", "template_autopilot", "revenue_autopilot", "roi_dashboard", "owner_briefing", "playbooks", "outcome_billing")

SNAPSHOT = {
    "free": {"price": (None, None, None), "public": False, "trial": False, "quotas": {
        "max_whatsapp_numbers": 1, "max_team_members": 1, "max_automation_flows": 1, "max_contacts": 200,
        "max_broadcast_recipients_per_month": 20, "ai_replies_included_per_month": 0, "max_knowledge_sources": 0}},
    "trial": {"price": (None, None, None), "public": False, "trial": True, "quotas": {
        "max_whatsapp_numbers": 1, "max_team_members": 3, "max_automation_flows": 5, "max_contacts": 1000,
        "max_broadcast_recipients_per_month": 20, "ai_replies_included_per_month": 200, "max_knowledge_sources": 2}},
    "starter": {"price": (79900, 71900, 63900), "public": True, "trial": False, "quotas": {
        "max_whatsapp_numbers": 1, "max_team_members": 3, "max_automation_flows": 5, "max_contacts": 2000,
        "max_broadcast_recipients_per_month": 2000, "ai_replies_included_per_month": 500, "max_knowledge_sources": 3}},
    "growth": {"price": (129900, 116900, 103900), "public": True, "trial": False, "quotas": {
        "max_whatsapp_numbers": 3, "max_team_members": 8, "max_automation_flows": 20, "max_contacts": 10000,
        "max_broadcast_recipients_per_month": 10000, "ai_replies_included_per_month": 2000, "max_knowledge_sources": 10}},
    "scale": {"price": (599900, 539900, 479900), "public": False, "trial": False, "quotas": {
        "max_whatsapp_numbers": 10, "max_team_members": 20, "max_automation_flows": 50, "max_contacts": 50000,
        "max_broadcast_recipients_per_month": 50000, "ai_replies_included_per_month": 10000, "max_knowledge_sources": 25}},
    "enterprise": {"price": (None, None, None), "public": False, "trial": False, "quotas": {k: 999999 for k in (
        "max_whatsapp_numbers", "max_team_members", "max_automation_flows", "max_contacts", "max_broadcast_recipients_per_month",
        "ai_replies_included_per_month", "max_knowledge_sources")}},
}


def _plan(plan_id: str) -> dict:
    return next(p for p in PLANS if p["id"] == plan_id)


def _features(plan_id: str) -> dict[str, bool]:
    return features_of(SimpleNamespace(features=_plan(plan_id)["features"]))


def test_existing_plans_are_all_present():
    assert {p["id"] for p in PLANS} >= set(SNAPSHOT)

# Phase 3B allows exactly these new keys on top of the snapshot: the voice quota, and the three new feature switches.
PHASE3B_QUOTA_KEYS = ("voice_minutes_per_month",)
PHASE3B_FEATURE_KEYS = ("voice_notes", "review_engine", "ai_coach")


def test_prices_quotas_and_flags_unchanged():
    for plan_id, snap in SNAPSHOT.items():
        p = _plan(plan_id)
        assert (p["price_monthly"], p["price_quarterly"], p["price_yearly"]) == snap["price"], plan_id
        assert p["is_public"] is snap["public"], plan_id
        assert p["is_default_trial"] is snap["trial"], plan_id
        # Phase 2D adds max_templates and Phase 3B adds voice_minutes_per_month (tested below). Every other quota must match the snapshot exactly.
        assert {k: v for k, v in p["quotas"].items() if k not in ("max_templates", *PHASE3B_QUOTA_KEYS)} == snap["quotas"], plan_id


# Phase 2D: max_templates is the only quota key added since the snapshot was taken.
MAX_TEMPLATES = {"free": 10, "trial": 10, "starter": 10, "growth": 25, "pro": 50, "premium": 100, "scale": 999999, "enterprise": 999999}


def test_max_templates_quota_per_plan():
    for plan_id, limit in MAX_TEMPLATES.items():
        assert _plan(plan_id)["quotas"]["max_templates"] == limit, plan_id


def test_original_features_unchanged():
    for plan_id, expected in ORIGINAL_FEATURES.items():
        got = _features(plan_id)
        for key, value in expected.items():
            assert got[key] is value, f"{plan_id}.{key}"



def test_new_features_are_off_on_existing_plans():
    from app.services.plan_catalog import NEW_FEATURE_KEYS
    for plan_id in SNAPSHOT:
        got = _features(plan_id)
        for key in NEW_FEATURE_KEYS:
            assert got.get(key) is False, f"{plan_id}.{key} must be explicitly off"


def test_pro_and_premium_definitions():
    from app.services.plan_catalog import PREMIUM_QUOTAS, PRO_QUOTAS
    pro, premium = _plan("pro"), _plan("premium")
    assert (pro["price_monthly"], pro["price_quarterly"], pro["price_yearly"]) == (299900, 269900, 239900)
    assert (premium["price_monthly"], premium["price_quarterly"], premium["price_yearly"]) == (499900, 449900, 399900)
    assert pro["is_public"] is True and premium["is_public"] is True  # Pro ("id pro" row, shown as Premium) and Premium Plus are public
    assert pro["quotas"] == PRO_QUOTAS and premium["quotas"] == PREMIUM_QUOTAS
    assert PRO_QUOTAS["max_whatsapp_numbers"] == 5 and PREMIUM_QUOTAS["ai_replies_included_per_month"] == 15000

    pro_on = {"copilot", "template_autopilot", "owner_briefing", "roi_dashboard", "playbooks"}
    assert {k for k, v in _features("pro").items() if k in pro_on} == pro_on
    assert _features("pro")["revenue_autopilot"] is False and _features("pro")["outcome_billing"] is False
    assert _features("premium")["revenue_autopilot"] is True and _features("premium")["outcome_billing"] is True
    # Pro keeps every feature Growth has
    assert all(_features("pro")[k] for k in ORIGINAL_FEATURES["growth"])


def test_client_view_hides_off_phase0_keys_so_existing_responses_are_unchanged():
    from app.services.entitlements import client_features_of
    for plan_id in ("starter", "growth", "free", "trial", "scale", "enterprise"):
        plan = SimpleNamespace(features=_plan(plan_id)["features"])
        assert client_features_of(plan) == ORIGINAL_FEATURES[plan_id], plan_id
    assert set(client_features_of(SimpleNamespace(features=_plan("pro")["features"]))) >= {"copilot", "playbooks"}


def test_has_feature_defaults_to_on_for_missing_keys():
    # Backend gating treats a key the plan doesn't mention as ON (existing rule). Only Phase 0 keys are explicitly off on purpose.
    from app.services.entitlements import features_of
    assert features_of(SimpleNamespace(features={})) == {k: True for k in features_of(SimpleNamespace(features={}))}


# ---- behaviour against the real app (uses the shared test database) -----------------------------------------------------------

import os  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from fastapi import APIRouter, Depends  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.main import app  # noqa: E402
from app.models.billing import PaymentLink  # noqa: E402
from app.models.tenant import Tenant  # noqa: E402
from app.services import billing  # noqa: E402
from app.services.ai import agent as ai_agent  # noqa: E402
from app.services.entitlements import require_feature  # noqa: E402
from tests.conftest import ROOT, db_session  # noqa: E402
from tests.test_automation import _enable_ai, fake_llm, texts  # noqa: E402
from tests.test_billing_pipeline import OWN_KEYS, _rzp_reset, rzp  # noqa: E402,F401 (fixtures)
from tests.test_plans_admin import set_plan  # noqa: E402

_probe = APIRouter()


@_probe.get("/_phase0/copilot-probe", dependencies=[Depends(require_feature("copilot"))])
async def _copilot_probe() -> dict:
    """Test-only route: proves require_feature('copilot') behaves like any other gated route. Not part of the product."""
    return {"ok": True}


app.include_router(_probe, prefix="/api")


async def test_copilot_route_is_gated_by_plan(ws):
    await set_plan(ws, "starter")
    r = await ws.get("/_phase0/copilot-probe")
    assert r.status_code == 402
    assert r.json()["detail"]["feature"] == "copilot" and r.json()["detail"]["upgrade"] is True

    await set_plan(ws, "pro")
    assert (await ws.get("/_phase0/copilot-probe")).status_code == 200

    await set_plan(ws, "premium")
    assert (await ws.get("/_phase0/copilot-probe")).status_code == 200


async def test_lapse_treats_pro_and_premium_like_starter_and_growth(ws):
    past = datetime.now(timezone.utc) - timedelta(days=10)  # well past the 2-day grace period
    for plan_id in ("starter", "growth", "pro", "premium"):
        await set_plan(ws, plan_id, plan_expires_at=past, status="active")
        await billing.housekeeping()
        async with await db_session() as db:
            assert (await db.get(Tenant, uuid.UUID(ws.tenant_id))).plan_id == "free", plan_id


async def test_free_plan_skips_ai_even_with_own_key(wsa, meta, monkeypatch):
    await set_plan(wsa, "trial")
    await _enable_ai(wsa)  # BYOK while on the trial, where AI is on
    await set_plan(wsa, "free")  # the trial ended and the workspace fell back to Free
    calls: list = []
    real_complete = ai_agent.complete

    async def counting(api_key, **kw):
        calls.append(1)
        return await real_complete(api_key, **kw)

    monkeypatch.setattr(ai_agent, "complete", counting)
    await wsa.inbound("How long is the delivery time?")
    assert texts(meta) == [] and calls == []  # no AI reply, no model call, and no error sent to the customer


async def test_starter_byok_ai_runs_as_before(wsa, meta, monkeypatch):
    await set_plan(wsa, "starter")
    await _enable_ai(wsa)
    fake_llm(monkeypatch, reply="Delivery takes 2-3 days.")
    await wsa.inbound("How long is the delivery time?")
    assert texts(meta) == ["Delivery takes 2-3 days."]


async def test_free_plan_cannot_enable_ai_but_can_turn_it_off(wsa):
    await set_plan(wsa, "free")
    r = await wsa.put("/ai/config", json={"enabled": True, "api_key": "sk-ant-test-key-123456"})
    assert r.status_code == 402 and r.json()["detail"]["feature"] == "ai_agent"
    assert (await wsa.put("/ai/config", json={"enabled": False})).status_code == 200


async def test_contacts_expose_opt_in_fields_read_only(wsa):
    await wsa.inbound("hi", from_="919811113333")
    body = (await wsa.get("/contacts")).json()
    items = body["items"] if isinstance(body, dict) else body
    item = next(c for c in items if c["phone"].endswith("9811113333"))
    for key in ("whatsapp_opt_in", "opt_in_source", "opt_in_at", "opted_out_at"):
        assert key in item and item[key] is None


async def test_manual_payment_link_records_its_source(ws, rzp):  # noqa: F811
    assert (await ws.put("/payments/settings", json={"key_id": OWN_KEYS[0], "key_secret": OWN_KEYS[1]})).status_code == 200
    r = await ws.post("/payments/links", json={"amount": 50000, "currency": "INR", "description": "Test order"})
    assert r.status_code == 201, r.text
    async with await db_session() as db:
        link = (await db.execute(select(PaymentLink).where(PaymentLink.tenant_id == uuid.UUID(ws.tenant_id))
                                 .order_by(PaymentLink.created_at.desc()))).scalars().first()
        assert link.source == "manual" and link.conversation_id is None and link.automation_flow_id is None and link.broadcast_id is None


def test_migrations_downgrade_then_upgrade_again():
    """head -> 0008 -> head on the test database. Downgrade removes only what 0009/0010 added; upgrade restores it."""
    env = {**os.environ}
    eng = sa.create_engine(env["DATABASE_URL_SYNC"])
    with eng.begin() as c:  # a downgrade refuses while a workspace is on Pro/Premium, so move test workspaces off them first
        c.execute(sa.text("UPDATE tenants SET plan_id = 'growth' WHERE plan_id IN ('pro', 'premium')"))

    def alembic(*args: str) -> None:
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT, env=env, check=True, capture_output=True)

    try:
        alembic("downgrade", "0008")
        with eng.connect() as c:
            assert c.execute(sa.text("SELECT count(*) FROM plans WHERE id IN ('pro','premium')")).scalar_one() == 0
            assert c.execute(sa.text("SELECT count(*) FROM information_schema.columns WHERE table_name='contacts' AND column_name='whatsapp_opt_in'")).scalar_one() == 0
            assert c.execute(sa.text("SELECT count(*) FROM information_schema.columns WHERE table_name='payment_links' AND column_name='source'")).scalar_one() == 0
            assert c.execute(sa.text("SELECT features::text LIKE '%copilot%' FROM plans WHERE id='starter'")).scalar_one() is False
    finally:
        alembic("upgrade", "head")
    with eng.connect() as c:
        assert c.execute(sa.text("SELECT price_monthly, price_quarterly, price_yearly, is_public FROM plans WHERE id='pro'")).one() == (299900, 269900, 239900, True)
        assert c.execute(sa.text("SELECT price_monthly FROM plans WHERE id='premium'")).scalar_one() == 499900
        feats = c.execute(sa.text("SELECT features FROM plans WHERE id='growth'")).scalar_one()
        assert feats["copilot"] is False and feats["ai_agent"] is True
    eng.dispose()


def test_phase3b_keys_are_on_for_pro_and_premium_and_explicitly_off_elsewhere():
    from app.services.plan_catalog import PLANS
    for p in PLANS:
        for key in PHASE3B_FEATURE_KEYS:
            assert p["features"].get(key) is (p["id"] in ("pro", "premium")), f"{p['id']}.{key}"


def test_voice_minutes_quota_per_plan():
    expected = {"pro": 300, "premium": 1000}
    for p in __import__("app.services.plan_catalog", fromlist=["PLANS"]).PLANS:
        assert p["quotas"]["voice_minutes_per_month"] == expected.get(p["id"], 0), p["id"]
