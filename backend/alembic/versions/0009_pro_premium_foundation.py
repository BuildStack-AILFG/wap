"""Pro and Premium plans (hidden), plus Phase 0 feature keys switched off on every existing plan.

Revision ID: 0009
Revises: 0008

Additive only. Existing plan rows keep their prices, quotas and existing feature values. This migration:
  - adds the seven new feature keys with value false to the `features` JSON of every existing plan row (existing values win),
  - inserts the `pro` and `premium` plan rows if they are missing (is_public = false, so they are not listed on the public site).

Values are written out here on purpose. Migrations must not depend on app/services/plan_catalog.py, which changes over time.
Downgrade removes only what this revision added. It refuses to drop a plan that a workspace still uses.
"""
from __future__ import annotations

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '0009'
down_revision: Union[str, None] = '0008'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_FEATURE_KEYS = ("copilot", "template_autopilot", "revenue_autopilot", "roi_dashboard", "owner_briefing", "playbooks", "outcome_billing")

_PRO_FEATURES = {"ai_agent": True, "conversation_analytics": True, "campaign_reports": True, "sales_reports": True, "assignment_rules": True,
                 "api_access": True, "integrations": True, "copilot": True, "template_autopilot": True, "owner_briefing": True,
                 "roi_dashboard": True, "playbooks": True, "revenue_autopilot": False, "outcome_billing": False}
_PREMIUM_FEATURES = {**_PRO_FEATURES, "revenue_autopilot": True, "outcome_billing": True}

_PRO_QUOTAS = {"max_whatsapp_numbers": 5, "max_team_members": 15, "max_automation_flows": 50, "max_contacts": 25000,
               "max_broadcast_recipients_per_month": 25000, "ai_replies_included_per_month": 5000, "max_knowledge_sources": 25}
_PREMIUM_QUOTAS = {"max_whatsapp_numbers": 10, "max_team_members": 30, "max_automation_flows": 150, "max_contacts": 100000,
                   "max_broadcast_recipients_per_month": 100000, "ai_replies_included_per_month": 15000, "max_knowledge_sources": 60}

_NEW_PLANS = [
    {"id": "pro", "name": "Pro", "price_monthly": 299900, "price_quarterly": 269900, "price_yearly": 239900,
     "quotas": _PRO_QUOTAS, "features": _PRO_FEATURES},
    {"id": "premium", "name": "Premium", "price_monthly": 499900, "price_quarterly": 449900, "price_yearly": 399900,
     "quotas": _PREMIUM_QUOTAS, "features": _PREMIUM_FEATURES},
]


def upgrade() -> None:
    conn = op.get_bind()
    # Existing values win over the defaults: `defaults || features` keeps every key the row already has.
    defaults = json.dumps({k: False for k in NEW_FEATURE_KEYS})
    conn.execute(sa.text(
        "UPDATE plans SET features = (CAST(:defaults AS jsonb) || COALESCE(features::jsonb, '{}'::jsonb))::json"
    ), {"defaults": defaults})

    for plan in _NEW_PLANS:
        conn.execute(sa.text(
            "INSERT INTO plans (id, name, price_monthly, price_quarterly, price_yearly, quotas, features, is_public, is_default_trial) "
            "VALUES (:id, :name, :pm, :pq, :py, CAST(:quotas AS json), CAST(:features AS json), false, false) "
            "ON CONFLICT (id) DO NOTHING"
        ), {"id": plan["id"], "name": plan["name"], "pm": plan["price_monthly"], "pq": plan["price_quarterly"], "py": plan["price_yearly"],
            "quotas": json.dumps(plan["quotas"]), "features": json.dumps(plan["features"])})


def downgrade() -> None:
    conn = op.get_bind()
    in_use = conn.execute(sa.text(
        "SELECT count(*) FROM tenants WHERE plan_id IN ('pro', 'premium')"
    )).scalar_one()
    if in_use:
        raise RuntimeError(f"Cannot remove Pro/Premium: {in_use} workspace(s) are still on them. Move them to another plan first.")

    conn.execute(sa.text("DELETE FROM plans WHERE id IN ('pro', 'premium')"))
    # Remove only the keys this revision added. JSON `-` works on jsonb, so cast there and back.
    conn.execute(sa.text(
        "UPDATE plans SET features = (features::jsonb - CAST(:keys AS text[]))::json"
    ), {"keys": list(NEW_FEATURE_KEYS)})
