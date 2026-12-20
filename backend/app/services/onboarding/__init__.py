"""Smart onboarding: reads the owner's inputs, drafts a set of items, and applies the approved ones through the tools executor.

Gate: every route and every background step checks the `playbooks` feature for the tenant. Nothing here names a plan.
"""

from __future__ import annotations

FEATURE = "playbooks"
STAGES = ("website", "suggest", "sample", "items")  # run in this order; each is recorded when done, so a run can resume
# Default AI calls per setup run. The live value is the platform setting AI_CALLS_SETTING (see generate.ai_call_cap).
# What the calls are used for, in order: 1 industry suggestion, 1 batch of FAQ drafts, then one call per
# "Tell the AI what to change" request. Calls past the cap are skipped and the owner's own answers are used instead.
MAX_AI_CALLS_PER_RUN = 6
AI_CALLS_SETTING = "onboarding_ai_calls_per_run"
SAMPLE_LIMIT = 1500  # most recent inbound + outbound messages
LOOKBACK_DAYS = 180
REVIEW_ALWAYS = ("price", "policy")  # these start as needs_review and must be approved before go-live
ITEM_TYPES = ("faq", "price", "policy", "agent_settings", "template", "automation", "segment", "first_campaign")
ITEM_STATUSES = ("needs_review", "ready", "edited", "disabled", "applied", "wont_fit")


class OnboardingError(Exception):
    """A user-facing problem with an input or a step. The message is safe to show the owner."""
