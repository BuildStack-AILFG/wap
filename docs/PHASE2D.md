# Phase 2D: decisions and pre-release fixes (not deployed)

Branch: `feature/pro-phase2d`, created from `feature/pro-phase2c`.
Migration head: **0014** (`0014_max_templates_quota`, down_revision 0013).
Status: committed locally only. Not pushed, deployed or merged.

## 1. Decisions implemented

| ID | Decision | Implementation | Where |
|----|----------|----------------|-------|
| O2 | When a template that a waiting onboarding first campaign depends on becomes APPROVED, create one pending `send_broadcast` approval. Never send automatically. Idempotent. | `golive.on_template_approved` finds `first_campaign` items waiting on that template name and re-runs `_campaign` as a system actor. It only creates approvals through the executor, which always makes a pending `AiPendingAction`. The campaign item moves to `applied`. The status webhook calls it after an APPROVED status commit. | `services/onboarding/golive.py`, `services/whatsapp/inbound.py` |
| O3 | Quota `max_templates`: starter 10, growth 25, pro 50, premium 100, free/trial 10, scale/enterprise unlimited. Enforced on new template creates only. Existing templates above the limit are never deleted or blocked. | Quota keys in `plan_catalog.py`. Migration 0014 merges the key into the `plans.quotas` JSON for existing rows. `quotas.enforce_template_create` counts non-deleted templates. Called from the create and duplicate endpoints and from both AI create tools. | `services/plan_catalog.py`, `alembic/versions/0014_max_templates_quota.py`, `services/quotas.py`, `api/templates.py`, `services/tools/builtin.py` |
| O5 | If the FAQ AI call fails, create no FAQ items with empty answers. Create one "AI couldn't draft your FAQs" item with a Retry action that respects the AI call cap. | `generate.draft_faq_answers` makes one capped AI call. Topics with no answer get one `faq_retry` item. `POST /onboarding/items/{id}/retry` runs `retry_faq_drafts` and returns 422 `ai_cap` when the cap is reached. | `services/onboarding/generate.py`, `api/onboarding.py`, `frontend/src/app/dashboard/onboarding/page.tsx` |
| O6 | Purchase guard allows quote/checkout of a hidden plan equal to the workspace's current plan (renewal). New purchases of hidden plans stay blocked. | `billing._hidden_plan_guard` returns early when `tenant.plan_id == plan_id`. | `api/billing.py` |
| O7 | Public pricing copy for Starter, Pro, Premium and Premium Plus, with the specified audience lines. Revenue autopilot and outcome billing marked "Coming soon". Remove "every feature" claims and outdated FAQ lines. | `plans.ts` copy, `PricingTable.tsx` (`COMING_SOON` list and badge), pricing page FAQ, homepage pricing copy. | `frontend/src/lib/site/plans.ts`, `components/site/PricingTable.tsx`, `app/(site)/pricing/page.tsx`, `components/landing/HomePricingSection.tsx` |
| O8 | Count an AI call toward `onboarding_ai_calls_per_run` whenever the request reaches the provider (success or provider error). Do not count calls refused before sending. | Already true in the 2C code: `_ai_json` checks the cap, then meters, then increments `run.ai_calls_used`, then calls the provider. Refusals (cap, AI unavailable, feature off) return before the increment. **No code change was needed.** Covered by tests. | `services/onboarding/generate.py` |
| O9 | Owner briefing and team summary hour pickers limited to 06:00–23:00 in the UI. Backend unchanged. | Hour options are 06..23. A saved hour outside that range is shown as a disabled option "(outside 06:00–23:00)". | `components/dashboard/OwnerBriefingTab.tsx`, `app/dashboard/team/page.tsx` |

## 2. Fixes with root causes

### T1: MissingGreenlet in `payment_links.poll_open_links`
- **Root cause:** all open links were polled through one shared `AsyncSession`. A rollback after one link's error expired the ORM objects loaded for the other links. The next attribute access on an expired object triggered a lazy load outside the greenlet, raising `sqlalchemy.exc.MissingGreenlet`.
- **Fix:** ids are read in one session. Each link is then polled in its own session from `db_session.async_session_factory()`. An error rolls back only that link's session.
- **Verification:** `test_t1_poller_with_open_links_logs_no_error`. Before the fix, the test reproduced `MissingGreenlet` on the second link (1 of 3 links polled). After the fix, all links are polled and no error is logged.

### T2: SAWarning "fully NULL primary key identity"
- **Root cause:** a broadcast with `template_id = None` (for example, one picked up by the scheduler tick in status "sending") reached `broadcasts._send_loop`, which called `session.get(WhatsAppTemplate, None)`. Traced with a hook on `AsyncSession.get` that pointed to this call site.
- **Fix:** `tpl = await db.get(WhatsAppTemplate, b.template_id) if b.template_id else None`. The failure path (mark failed, "Template is not approved…") is unchanged.
- **Verification:** `test_t2_scheduler_tick_with_a_broadcast_without_template_gives_no_sqlalchemy_warning`. The full suite was run with `-W default::sqlalchemy.exc.SAWarning` three times and printed **0** SAWarning lines in each run.

### T4: gated API calls from the frontend
- **Root cause:** dashboard pages called gated endpoints without checking the feature first. Examples: `analytics.overview` on the dashboard home page, and the AI draft panel on the templates page.
- **Fix:** the dashboard home page calls `analytics.overview` only when `useHasFeature("conversation_analytics")` is true. The templates page renders `<UpgradeGate feature="ai_agent" inline />` instead of the AI panel when the feature is missing. The onboarding call was already gated.
- **Verification:** the walkthrough recorded **0 HTTP 402 responses and 0 console errors** for each of the five plans (free, starter, growth, pro, premium). A detector check in `qa/phase2d.mjs` confirms that a deliberate gated call on Free is recorded as a 402, so the zero count is meaningful.

## 3. Tests

### Backend, automated, `wa_test` only
- `tests/test_phase2d.py` (new), 21 tests: T1, T2, O6 (4), O3 (4), O8 (4), O5 (4), O2 (3).
- `tests/test_plan_gating.py`: the snapshot test now excludes `max_templates` and checks it separately (`test_max_templates_quota_per_plan`).
- `tests/test_phase2b_onboarding.py::test_edit_and_regenerate_an_item` and `tests/test_phase2c_part1.py::test_apply_everything_leaves_review_faqs_as_drafts_and_says_how_many`: both now supply FAQ drafts through `_fake_ai`. Reason: O5 removed the empty FAQ rows these tests depended on. Each test's purpose is unchanged.
- **Full backend suite, three consecutive runs: 354 passed, 0 failed, 0 SAWarning** (each run about 2.5 minutes). Also confirmed: `alembic heads` = `0014 (head)`.
- Frontend: `npx tsc --noEmit` exit 0. `npx eslint` on all changed frontend files exit 0.

### Browser QA, `wa_qa` only
Rebuilt from scratch (drop, create, `alembic upgrade head` to 0014, `seed_plans.py`, `seed_qa.py`). Scripts live in `qa/`. Output in `docs/qa/phase2d/`.

| Script | Result |
|--------|--------|
| `walkthrough.mjs` (5 plans) | 0 console errors and 0 HTTP 402 responses on free, starter, growth, pro, premium. Gated pages (roi, settings-briefing, ai-actions, onboarding) show GATED on free, starter and growth, and open on pro and premium. |
| `onboarding.mjs` | 22/22 |
| `golive.mjs` | 9/9 |
| `flows.mjs` | 54/54 |
| `phase2d.mjs` (new) | 27/27 |

`phase2d.mjs` covers:
- **Pricing:** the four audience lines; "Coming soon" for revenue autopilot and outcome billing; none of the outdated "every feature" lines remain.
- **ROI:** the API returns 200, and the page shows the seeded figures (conversations 3, leads 6, links paid 1, links created 1).
- **Briefing form:** the hour picker offers exactly 06..23. Enabling without the opt-in is refused. Opt-in without an owner number is refused. Opt-in with a number saves. Afterwards the test withdraws the opt-in and switches the briefing off again.
- **O2:** a signed APPROVED webhook (sent by `qa/send_template_status.py`, which signs with the account's app secret and refuses to run unless the database is `wa_qa`) returns 200. One pending send approval appears for the waiting campaign. A repeated webhook adds nothing. The campaign item moves to `applied`. The AI actions page shows the approval.
- **max_templates:** a starter workspace at its limit of 3 shows "Your plan allows 3 templates. Upgrade your plan to add more." The override is reset afterwards.
- **T4 detector:** no 402 and no console errors on the Free dashboard load. A deliberate gated call is recorded as a 402.

Screenshots: `docs/qa/phase2d/pricing.png`, `roi.png`, `briefing-opt-in-refused.png`, `ai-actions-after-template-approval.png`, `template-limit-blocked.png`. Per-plan folders under `docs/qa/phase2d/` hold the walkthrough captures. Raw results: `phase2d-results.json`, `golive-checks.json`, `onboarding-checks.json`, `flows-checks.json`, `walkthrough-results.json`.

QA mock changes: `qa/fake_meta.py` now returns FAQ JSON (`{"faq": {topic: answer}}`) for the FAQ prompt. Before this, the mock returned text, the drafting path always failed, and golive's FAQ check failed on premium. The mock also now parses the `topics` list from the prompt.

## 4. Deviations

1. **Submit of an existing draft is not separately gated.** Create and duplicate are gated, because a draft already counts toward the total. Submitting an existing draft does not add a template, so it is not gated.
2. **Meta template sync (`whatsapp/templates.py`) is not gated.** Templates created in Meta are not blocked. The limit applies only to templates created in TalkForGrow, per the O3 decision that existing templates are never blocked.
3. **O8 needed no code change.** The 2C code already counted provider errors and did not count refused calls. Tests were added to lock this in.
4. **`pro` is a public plan** (`is_public: True`). The O6 admin-renewal test uses `enterprise`, which is hidden. The guard matters only for hidden plans.
5. **The QA mock needed a change** (see above). This is QA tooling only, not product code.
6. **Test-only change to two existing tests** (see section 3), needed because O5 removed empty FAQ rows.

## 5. Open items

1. **Owner answers never map to FAQ topics.** Owner answers are stored only under `services`, `hours`, `policy`, `offers` and `prices`. Playbook FAQ topic names (for example "doctors and departments", "timings") never match those keys, so an owner's answer does not fill its FAQ item. This is a pre-existing 2B/2C gap that needs a design decision. Not fixed.
2. **Copy still claims "every feature".** Still present in `components/landing/ValueStrip.tsx` ("Every feature on every paid plan"), `app/dashboard/settings` BillingTab (line ~151, "Every feature included"), and `lib/site/help.ts` ("try every feature"), plus `docs.ts`. Not in scope for O7, which covers plans.ts, the pricing page and the FAQ. Not changed.
3. **Team hub test is clock-dependent.** `tests/test_team_hub.py::test_today_list_open_task_mark_done_and_note` uses real "now + 30 min" and a today list. It failed at certain times of day in Asia/Kolkata. It is pre-existing: it also fails on the untouched 2C code. It passed in all three suite runs here. Proposed fix (not applied, because it changes an existing test): use a fixed due time within today's date.
4. **An empty-audience campaign stays `waiting`**, not failed, until its audience has contacts. Intended for now, so it can start later, but it may look stuck to the owner.
5. **GitHub push returns 403** for account `himanshu2212singh`. Unresolved from earlier phases. Nothing has been pushed.

## 6. Not done in this phase (by instruction)

- No push, deploy or merge.
- No change to whatsapp-automation-db or any remote database.
- No change to plan prices or existing quotas.
