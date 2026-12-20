"""Smart onboarding: reads the owner's inputs, drafts a set of items, and applies the approved ones through the tools executor.

Gate: every route and every background step checks the `playbooks` feature for the tenant. Nothing here names a plan.
"""

from __future__ import annotations

FEATURE = "playbooks"
STAGES = ("website", "suggest", "sample", "items")  # run in this order; each is recorded when done, so a run can resume
MAX_AI_CALLS_PER_RUN = 3  # hard cap: suggest the industry, draft FAQs, draft policy text
SAMPLE_LIMIT = 1500  # most recent inbound + outbound messages
LOOKBACK_DAYS = 180
REVIEW_ALWAYS = ("price", "policy")  # these start as needs_review and must be approved before go-live
ITEM_TYPES = ("faq", "price", "policy", "agent_settings", "template", "automation", "segment", "first_campaign")
ITEM_STATUSES = ("needs_review", "ready", "edited", "disabled", "applied", "wont_fit")


class OnboardingError(Exception):
    """A user-facing problem with an input or a step. The message is safe to show the owner."""
