"""Revenue autopilot (Phase 3A). Gated only by the `revenue_autopilot` feature key (internal plan `premium`).

Modules
- plays.py: the four plays as data and their audience queries.
- engine.py: caps, budget, quiet hours, opt-in, the 72h gap, standing authorization, first-batch review, sends,
  the opportunity scan, attribution and the scheduler job.

Tenant settings live in tenants.settings["revenue_autopilot"]; the defaults below apply until the owner changes them.
"""

from __future__ import annotations

from datetime import timedelta

FEATURE = "revenue_autopilot"
SETTING = "revenue_autopilot"

SCAN_EVERY = timedelta(hours=6)          # money-on-the-table snapshot, per tenant
PLAY_RUN_EVERY = timedelta(minutes=10)   # an authorized play is evaluated at most this often (the sends are capped anyway)
ATTRIBUTION_WINDOW_PAYMENT = timedelta(days=7)
ATTRIBUTION_WINDOW_OTHER = timedelta(days=14)
CONTACT_GAP = timedelta(hours=72)        # one autopilot message per contact per 72h, across all plays

DEFAULT_DAILY_CAPS = {"payment_recovery": 50, "renewal_reminder": 50, "lead_followup": 25, "win_back": 25, "review_request": 50}
DEFAULT_MONTHLY_BUDGET_PAISE = 100_000   # Rs 1,000 across all plays
DEFAULT_QUIET_HOURS = {"start": 10, "end": 20}   # local hours, tenant timezone: send from 10:00 up to (not including) 20:00
DEFAULT_CONTACT_GAP_HOURS = 72

MAX_DAILY_CAP = 1000
MAX_MONTHLY_BUDGET_PAISE = 10_000_000    # Rs 100,000

QUALITY_ORDER = {"RED": 3, "YELLOW": 2, "GREEN": 1}
