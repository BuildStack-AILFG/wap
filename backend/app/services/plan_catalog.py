"""
The plan catalogue: prices, quotas and feature switches for every plan.

Prices are INR paise *per month* for each billing period. This is only the starting point: `scripts/seed_plans.py` inserts plans that are
missing, and migration 0004 moves existing databases onto it once. After that the platform admin edits plans in the admin console, so
re-deploying never overwrites them. `frontend/src/lib/site/plans.ts` holds the same numbers as a fallback for the public site.

Commercial model (modelled on Interakt): the trial is the full product with very limited outbound messaging and a few advanced features
locked. Each higher paid plan keeps what the lower plans include and adds volume and some extra features (gated by feature keys), so upgrading is
a question of "how much" and of "which features".
"""

from __future__ import annotations

# Feature switches an admin can flip per plan. A feature missing from a plan's `features` dict is ON.
FEATURES: dict[str, dict[str, str]] = {
    "ai_agent": {"label": "AI agent", "blurb": "Answers customers automatically from your knowledge base."},
    "conversation_analytics": {"label": "Conversation analytics", "blurb": "Response times, volumes and agent performance."},
    "campaign_reports": {"label": "Campaign reports", "blurb": "Delivery, read and reply reports for every broadcast."},
    "sales_reports": {"label": "Sales reports", "blurb": "Pipeline, win-rate and revenue reports."},
    "assignment_rules": {"label": "Auto-assignment rules", "blurb": "Route new chats to the right teammate automatically."},
    "api_access": {"label": "API keys & webhooks", "blurb": "Send messages and receive events from your own systems."},
    "integrations": {"label": "App integrations", "blurb": "Shopify, WooCommerce, Razorpay and other event triggers."},
    # Pro / Premium features (Phase 0). Off on every existing plan.
    "copilot": {"label": "AI copilot", "blurb": "Ask in plain language to run campaigns, templates and settings."},
    "template_autopilot": {"label": "Template autopilot", "blurb": "AI drafts, submits and fixes rejected templates."},
    "revenue_autopilot": {"label": "Revenue autopilot", "blurb": "Automatic payment reminders, follow-ups and win-back."},
    "roi_dashboard": {"label": "ROI dashboard", "blurb": "Revenue attributed to TalkForGrow and the lead-to-paid funnel."},
    "owner_briefing": {"label": "Owner briefing", "blurb": "A daily summary of your business on WhatsApp."},
    "playbooks": {"label": "Industry playbooks", "blurb": "One-click setup for your industry."},
    "outcome_billing": {"label": "Outcome billing", "blurb": "Pay per result instead of a flat monthly fee."},
    # Phase 3B. ON for pro and premium only; every other plan is explicitly OFF (see the post-processing below the plan list).
    "voice_notes": {"label": "Voice notes", "blurb": "Listens to customer voice notes and lets the AI answer them."},
    "review_engine": {"label": "Review engine", "blurb": "Asks happy customers for a Google review and collects private feedback."},
    "ai_coach": {"label": "AI coach", "blurb": "A weekly report of what customers ask that your AI could not answer."},
}

# Keys added in Phase 0. They are OFF unless a plan turns them on, and existing plans are explicitly OFF for them.
NEW_FEATURE_KEYS = ("copilot", "template_autopilot", "revenue_autopilot", "roi_dashboard", "owner_briefing", "playbooks", "outcome_billing",
                    "voice_notes", "review_engine", "ai_coach")

TRIAL_DAYS_DEFAULT = 14

_UNLIMITED = 999999
_ALL_ON = {k: k not in NEW_FEATURE_KEYS for k in FEATURES}
# Locked on the trial and on the free plan a lapsed trial falls back to. The WhatsApp AI agent deliberately stays on for the trial.
_TRIAL_FEATURES = {**_ALL_ON, "conversation_analytics": False, "campaign_reports": False, "sales_reports": False, "assignment_rules": False,
                   "api_access": False, "integrations": False}
_FREE_FEATURES = {**_TRIAL_FEATURES, "ai_agent": False}

# ---- Pro and Premium: edit prices, quotas and features HERE ------------------------------------------------------------
# Prices are paise per month. Quarterly is about 10% off and yearly about 20% off, rounded down to the nearest ₹1 (same as Growth).
PRO_PRICE_MONTHLY = 299900
PRO_PRICE_QUARTERLY = 269900
PRO_PRICE_YEARLY = 239900
PREMIUM_PRICE_MONTHLY = 499900
PREMIUM_PRICE_QUARTERLY = 449900
PREMIUM_PRICE_YEARLY = 399900

PRO_QUOTAS = {
    "max_whatsapp_numbers": 5, "max_team_members": 15, "max_automation_flows": 50, "max_contacts": 25000,
    "max_broadcast_recipients_per_month": 25000, "ai_replies_included_per_month": 5000, "max_knowledge_sources": 25, "max_templates": 50,
    "voice_minutes_per_month": 300,
}
PREMIUM_QUOTAS = {
    "max_whatsapp_numbers": 10, "max_team_members": 30, "max_automation_flows": 150, "max_contacts": 100000,
    "max_broadcast_recipients_per_month": 100000, "ai_replies_included_per_month": 15000, "max_knowledge_sources": 60, "max_templates": 100,
    "voice_minutes_per_month": 1000,
}
# Pro = everything Growth has + these. Premium = Pro + the two below.
_PRO_FEATURES = {**_ALL_ON, "copilot": True, "template_autopilot": True, "owner_briefing": True, "roi_dashboard": True, "playbooks": True,
                 "revenue_autopilot": False, "outcome_billing": False, "voice_notes": True, "review_engine": True, "ai_coach": True}
_PREMIUM_FEATURES = {**_PRO_FEATURES, "revenue_autopilot": True, "outcome_billing": True}
# ------------------------------------------------------------------------------------------------------------------------

PLANS: list[dict] = [
    {
        "id": "free", "name": "Free", "price_monthly": None, "price_quarterly": None, "price_yearly": None, "is_default_trial": False, "is_public": False,
        "features": _FREE_FEATURES,
        "quotas": {"max_whatsapp_numbers": 1, "max_team_members": 1, "max_automation_flows": 1, "max_contacts": 200, "max_broadcast_recipients_per_month": 20,
                   "ai_replies_included_per_month": 0, "max_knowledge_sources": 0, "max_templates": 10},
    },
    {
        "id": "trial", "name": "Free trial", "price_monthly": None, "price_quarterly": None, "price_yearly": None, "is_default_trial": True, "is_public": False,
        "features": _TRIAL_FEATURES,
        "quotas": {"max_whatsapp_numbers": 1, "max_team_members": 3, "max_automation_flows": 5, "max_contacts": 1000, "max_broadcast_recipients_per_month": 20,
                   "ai_replies_included_per_month": 200, "max_knowledge_sources": 2, "max_templates": 10},
    },
    {
        "id": "starter", "name": "Starter", "price_monthly": 79900, "price_quarterly": 71900, "price_yearly": 63900, "is_default_trial": False, "is_public": True,
        "features": _ALL_ON,
        "quotas": {"max_whatsapp_numbers": 1, "max_team_members": 3, "max_automation_flows": 5, "max_contacts": 2000, "max_broadcast_recipients_per_month": 2000,
                   "ai_replies_included_per_month": 500, "max_knowledge_sources": 3, "max_templates": 10},
    },
    {
        "id": "growth", "name": "Pro", "price_monthly": 129900, "price_quarterly": 116900, "price_yearly": 103900, "is_default_trial": False, "is_public": True,
        "features": _ALL_ON,
        "quotas": {"max_whatsapp_numbers": 3, "max_team_members": 8, "max_automation_flows": 20, "max_contacts": 10000, "max_broadcast_recipients_per_month": 10000,
                   "ai_replies_included_per_month": 2000, "max_knowledge_sources": 10, "max_templates": 25},
    },
    {   # Public name "Premium". The internal id stays "pro" so no stored plan_id changes; the content is what was planned for Pro.
        "id": "pro", "name": "Premium", "price_monthly": PRO_PRICE_MONTHLY, "price_quarterly": PRO_PRICE_QUARTERLY, "price_yearly": PRO_PRICE_YEARLY,
        "is_default_trial": False, "is_public": True, "features": _PRO_FEATURES, "quotas": PRO_QUOTAS,
    },
    {   # Public name "Premium Plus". Internal id stays "premium"; the content is what was planned for Premium. Gets every feature.
        "id": "premium", "name": "Premium Plus", "price_monthly": PREMIUM_PRICE_MONTHLY, "price_quarterly": PREMIUM_PRICE_QUARTERLY,
        "price_yearly": PREMIUM_PRICE_YEARLY, "is_default_trial": False, "is_public": True, "features": _PREMIUM_FEATURES, "quotas": PREMIUM_QUOTAS,
    },
    {   # Retired tier: hidden from sale, still honoured for workspaces that bought it.
        "id": "scale", "name": "Scale", "price_monthly": 599900, "price_quarterly": 539900, "price_yearly": 479900, "is_default_trial": False, "is_public": False,
        "features": _ALL_ON,
        "quotas": {"max_whatsapp_numbers": 10, "max_team_members": 20, "max_automation_flows": 50, "max_contacts": 50000, "max_broadcast_recipients_per_month": 50000,
                   "ai_replies_included_per_month": 10000, "max_knowledge_sources": 25, "max_templates": _UNLIMITED},
    },
    {
        "id": "enterprise", "name": "Enterprise", "price_monthly": None, "price_quarterly": None, "price_yearly": None, "is_default_trial": False, "is_public": False,
        "features": _ALL_ON,
        "quotas": {k: _UNLIMITED for k in ("max_whatsapp_numbers", "max_team_members", "max_automation_flows", "max_contacts", "max_broadcast_recipients_per_month",
                                           "ai_replies_included_per_month", "max_knowledge_sources", "max_templates")},
    },
]

# Phase 3B: every plan gets an explicit value for the new feature keys (ON only on pro and premium; a missing key would count as ON)
# and the voice minutes quota (pro 300, premium 1000, others 0). Values already set on a plan are kept.
PHASE3B_FEATURE_KEYS = ("voice_notes", "review_engine", "ai_coach")
for _p in PLANS:
    _on = _p["id"] in ("pro", "premium")
    _p["features"] = {**{k: _on for k in PHASE3B_FEATURE_KEYS}, **_p["features"]}
    _p["quotas"] = {"voice_minutes_per_month": {"pro": 300, "premium": 1000}.get(_p["id"], 0), **_p["quotas"]}
