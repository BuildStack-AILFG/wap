# Phase 0: Pro and Premium foundation

Branch: `feature/pro-premium-foundation` (not committed, not pushed, not deployed).

Phase 0 adds the foundation for two hidden plans, **Pro** and **Premium**. Starter, Growth, Scale, Enterprise, Trial and Free keep their prices, quotas and behaviour. The one behaviour change is the explicit Free fix in step 4.

## What changed, by step

### 1. Snapshot tests (first)
- `backend/tests/test_plan_gating.py` records prices, quotas, `is_public`, `is_default_trial` and the seven original features for every existing plan. The values are literals in the test.
- These were run on the unchanged code and passed before any other change.

### 2. New feature keys (all off on existing plans)
- `backend/app/services/plan_catalog.py`: `FEATURES` gains `copilot`, `template_autopilot`, `revenue_autopilot`, `roi_dashboard`, `owner_briefing`, `playbooks`, `outcome_billing`. `NEW_FEATURE_KEYS` lists them.
- Every existing plan is explicitly `False` for these keys. `entitlements.features_of` still treats a missing key as ON, so the explicit `False` values matter.

### 3. Pro and Premium
- `backend/app/services/plan_catalog.py`: one commented block holds the prices and quotas. Pro is ₹2,999/month and Premium is ₹4,999/month, with the same quarterly and yearly discount as Growth. Both are `is_public = False`.
- Pro keeps every Growth feature and turns on `copilot`, `template_autopilot`, `owner_briefing`, `roi_dashboard` and `playbooks`. Premium adds `revenue_autopilot` and `outcome_billing`.
- `backend/alembic/versions/0009_pro_premium_foundation.py`: adds the seven keys as `false` to every existing plan row (existing values win), and inserts `pro` and `premium` if missing. Values are written in the migration, not imported from the catalogue. Downgrade removes only what it added and refuses if a workspace is still on Pro or Premium.
- `backend/scripts/seed_plans.py`: **no change needed**. It already iterates `PLANS`, so new databases get Pro and Premium.
- Lapse: `billing.housekeeping` lapses any plan not in `("free", "trial", "enterprise")`, so Pro and Premium follow the same 2-day grace path as Starter and Growth. Covered by a test.
- Purchasability: `api/billing.py` `quote` and `create_order` check `is_purchasable` only, which does not check `is_public`. So Pro and Premium can be bought by ID while hidden. This is the same as the retired `scale` plan. Documented, not changed.

### 4. Server-side `ai_agent` enforcement (the Free fix)
- `backend/app/services/entitlements.py`: `has_feature(db, tenant, key) -> bool` (never raises).
- `backend/app/services/automation/dispatcher.py`: the AI reply is skipped quietly when `ai_agent` is off (logged at info). Intent matching for custom replies is also skipped in that case, since it calls the model.
- `backend/app/services/automation/flow_engine.py`: the `ai_reply` node is skipped and logged as `skipped`.
- `backend/app/api/ai.py`: `PUT /ai/config` with `enabled: true` and `POST /ai/test` return the existing 402 upgrade response when `ai_agent` is off. Turning AI off is always allowed.
- Starter, Growth and Trial have `ai_agent = true`, so their behaviour is unchanged.

### 5. Contact opt-in (additive)
- `backend/alembic/versions/0010_optin_and_payment_attribution.py`: adds `contacts.whatsapp_opt_in`, `opt_in_source` and `opt_in_at`.
- **Deviation:** `contacts.opted_out` and `opted_out_at` already existed, so I did not add a second `opted_out_at`. The existing column is reused.
- `backend/app/models/contact.py`, `backend/app/api/contacts.py`: fields exposed read-only in the contact response. Broadcasts do not check them yet.

### 6. Payment-link attribution (additive)
- `backend/alembic/versions/0010_optin_and_payment_attribution.py`: adds `payment_links.conversation_id`, `source`, `broadcast_id` and `automation_flow_id`. Foreign keys are `ON DELETE SET NULL`, and each has an index.
- `backend/app/services/payment_links.py` `create()`: new optional keyword arguments, stored on the row.
- Populated at the three existing creation paths:
  - `api/billing.py` `POST /payments/links`: `source = "manual"`.
  - `services/automation/flow_engine.py` `send_payment_link`: `source = "automation"`, with the conversation and `ex.flow_id`.
  - `services/commerce.py` online checkout: `source = "inbox"`, with the conversation.
- `broadcast_id` and `"followup"` / `"ai_agent"` sources are **not populated**, because no payment-link path sends from those yet.

### 7. Frontend (minimal)
- `frontend/src/lib/site/plans.ts`: `FeatureKey` includes the seven keys. `FEATURE_LABELS` has their labels. `PRO_PREMIUM_FEATURES` and `isProPremiumFeature` are exported. The trial feature record includes the new keys as `false`.
- `frontend/src/lib/api.ts`: `FeatureKey` extended. `MeWorkspace.features` is `Partial<Record<…>>`, so a missing key is possible.
- `frontend/src/components/dashboard/UpgradeGate.tsx`: `planIncludes()` makes Pro and Premium keys locked unless explicitly `true`. Older keys stay available unless explicitly `false`, as before. For Pro and Premium keys the gate shows "Available on Pro/Premium" and the chips "Pro" and "Premium".
- Pro and Premium are **not** added to the public pricing page.

### Response shape (a decision made during this phase)
Two existing tests (`test_paid_plans_unlock_everything`, `test_admin_can_change_plan_extend_trial_and_override_limits`) assert that every value in the `features` object is `True`. Once the new keys are `False` on Starter and Growth, those assertions fail. The rule was that existing tests must pass without edits, so I did not edit them.

Instead, `entitlements.client_features_of()` is used in the four places that send features to the browser (`api/auth.py`, `api/public.py`, `api/admin.py` workspace detail). It leaves out Phase 0 keys that are off. For Starter and Growth the response is therefore exactly as before. Backend gating still uses the full `features_of`.
- The admin plan list (`_plan_out` in `api/admin.py`) still uses the full dict, so the admin can see and toggle every key.
- The frontend treats a missing Pro/Premium key as locked, which matches step 7.

## Migrations
- Head before Phase 0: `0008`.
- `0009_pro_premium_foundation` → `0010_optin_and_payment_attribution`. Current head: **`0010`** (checked with `alembic heads`).
- Both are additive. `0009` changes only the `features` JSON of plan rows and inserts two rows. `0010` adds nullable columns and indexes, with no backfill.

## How to test locally

The test suite drops and recreates the `public` schema on the database in `TEST_DATABASE_URL`. **Never point it at the dev database.**

1. Start a separate test database (this is what I used; port 55432 is the default in `backend/tests/conftest.py`):
   ```powershell
   docker run -d --name wa-test-db -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=wa_test -p 55432:5432 postgres:16
   ```
2. Run the full suite:
   ```powershell
   cd backend
   $env:TEST_DATABASE_URL = "postgresql://postgres:postgres@localhost:55432/wa_test"
   .venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
   ```
3. Only the Phase 0 tests:
   ```powershell
   .venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests/test_plan_gating.py
   ```
4. Frontend type check and lint:
   ```powershell
   cd frontend
   npx tsc --noEmit
   npx eslint src/components/dashboard/UpgradeGate.tsx src/lib/site/plans.ts src/lib/api.ts
   ```

Clean up when done: `docker rm -f wa-test-db`. The dev database container `whatsapp-automation-db` (port 5432) was not touched.

## Test results

- **Full backend suite: 200 passed** (`188` existing + `12` new). Run after all backend changes.
- Existing tests were not edited. The two that needed a response change were handled in code (see "Response shape").
- New tests in `backend/tests/test_plan_gating.py` (15 total, 3 of them the step-1 snapshots):
  - Snapshot of prices, quotas and flags for every existing plan, unchanged.
  - Original features unchanged; new keys explicitly off on existing plans.
  - Pro and Premium values (prices, quotas, features).
  - Client view leaves out off Phase 0 keys, so existing responses are unchanged.
  - Probe route under `require_feature("copilot")` (test-only route, not in production code): Starter gets 402 with the upgrade payload; Pro and Premium get 200.
  - Lapse: Starter, Growth, Pro and Premium all fall back to Free after the grace period.
  - Free with its own key: AI skipped, no model call, no message sent. Starter with its own key: AI reply sent as before.
  - Free cannot enable AI (402) but can turn it off (200).
  - Contact response includes the opt-in fields (null for existing contacts).
  - Manual payment link records `source = "manual"`.
  - Migrations: `head → 0008 → head` on the test database. Downgrade removes the columns and the two plans. Upgrade restores them with the expected values.
- Frontend: `tsc --noEmit` clean. ESLint on the three changed files: no errors. There are no frontend unit tests in the repo.

## Not done, or unsure

- **Other AI features are not gated.** Follow-up drafts (`services/followups.py`), lead scoring (`services/lead_scoring.py`), team-hub AI summaries and questions (`services/team_hub.py`), and template AI drafts (`api/templates.py` `/ai-draft`) still run on a Free workspace with its own key. The spec named only the dispatcher, the flow engine and `api/ai.py`. These should be gated the same way before Free is considered closed.
- **Hidden plans are purchasable by ID** (see step 3). Not tested end to end, because checkout needs a billing profile and Razorpay setup. I confirmed it by reading `api/billing.py` and `services/billing.py`.
- **Migration `0004` imports the live catalogue** (`from app.services.plan_catalog import PLANS`). Any change to `PLANS` also changes what `0004` writes when it runs on a database that has not yet reached it. Every existing database is already past `0004`, so this only matters for a fresh database built from migrations before the catalogue was changed. Worth fixing later by freezing its values.
- **Opt-in fields and payment-link attribution are written by nothing yet** except the three payment-link paths above. Broadcasts do not check opt-in, as the spec required.
- **The frontend gate was not checked in a browser.** The types and lint pass, and the logic is covered by reading, not by a visual test.
- **`client_features_of` is a design choice.** It keeps existing responses unchanged. The alternative was editing two existing tests, which the rules did not allow.
- **Backend migrations were not run against any non-test database**, as required. `0009` and `0010` were applied only to the local test database by the test session.
- Nothing is committed. `frontend/package-lock.json` and the root `package-lock.json` were already modified or untracked before this work and were left alone.

---

## Phase 0.1

Same branch, still uncommitted. Four items only: close the Free AI gap, block purchase of hidden plans, freeze migration 0004, and write a manual QA checklist.

### 1. Free AI gap closed
Each remaining AI entry point now checks `entitlements.has_feature(db, tenant, "ai_agent")` before any model call.

| Entry point | Free (AI off) | Starter / Growth (AI on) |
|---|---|---|
| `services/followups.py` `ai_nudge` (AI follow-up step) | Raises `AIUnavailable`, so `run_step` sends the step's backup text, or skips and logs the reason. No model call. | Unchanged. |
| `services/lead_scoring.py` `score_contact` (on-demand "score" button) | Raises `AIUnavailable("AI agent isn't included in this plan")`; the endpoint returns 409 with that message. No model call. | Unchanged. |
| `services/team_hub.py` `_ai_command` (plain-language commands) | Returns `None`, so the keyword commands (today, overdue, hot, deals, find…) still work without AI. | Unchanged. |
| `api/templates.py` `POST /templates/ai-draft` | Returns the standard 402 upgrade response. No model call. | Unchanged. |

Daily summaries (`team_hub._summary_for`) never called AI, so they needed no change.

Tests: `backend/tests/test_phase0_1.py`. Each Free case keeps an own key on the workspace (set on trial, then lapsed to Free), then asserts the model call list is empty. Each Starter case shows the same call still runs.

### 2. Hidden plans can't be bought by owners
- `api/billing.py`: new `_hidden_plan_guard`, called first in `POST /billing/quote` and `POST /billing/checkout`. If the plan has `is_public = False` and the caller is not a platform admin, it returns **403** `{"error": "This plan is not available yet."}`. It runs before the billing-profile check, so the message is shown first.
- Platform admins (`is_platform_admin`, by email) can still quote or buy hidden plans.
- Admin assignment (`PATCH /admin/workspaces/{id}` with `plan_id`) does not go through quote or checkout, so it is unchanged. Covered by a test.
- Starter and Growth quotes are unchanged (covered by a test).

**Caveat, and something to decide:** `scale` is also `is_public = False` (it was hidden in the 0004-era catalogue too). Before this change an owner could still buy it by ID (`is_purchasable` ignores `is_public`). **Owners can no longer buy `scale`** either. That follows the rule as written, but Phase 0 said not to change `scale`. If any workspace is meant to renew `scale` online, the guard needs an exception for it. Not changed here; please decide.

Also: a workspace that an admin moved to Pro cannot renew Pro online; an admin has to extend it or re-assign the plan. Same for Premium.

### 3. Migration 0004 frozen
- The live `plan_catalog.PLANS` import in `backend/alembic/versions/0004_plan_features_admin.py` is replaced by `_PLANS_AT_0004`, a literal copy of the plan list exactly as it was in commit `ba618c1`, the commit that added migration 0004. The values were generated from that commit's `plan_catalog.py`, not typed by hand.
- The comment above the literal explains why it is frozen.
- Existing databases are already past 0004, so they are not affected. The only case where it matters is a database rebuilt from migrations, and the seed still runs after migrations and only inserts missing plans.
- Test: `test_migration_0004_does_not_read_the_live_plan_catalogue` checks that the file does not import the catalogue and that the frozen values match the 0004-era numbers (Starter ₹799, Growth 2,000 AI replies, etc.).

### 4. Manual QA checklist
`docs/PHASE0_1_QA.md`: steps for Free, Starter, Growth and an admin-assigned Pro workspace on local dev; checks the upgrade gates, the AI settings toggle, the template AI draft button, the admin console and the pricing page. **Not run yet.** I did not drive a browser for this phase, so nothing in the checklist has been verified by hand.

### Test results (Phase 0.1)
- New tests: `backend/tests/test_phase0_1.py`, 16 tests, all passing.
- **Full backend suite: 216 passed** (200 from Phase 0 + 16 new). No existing test was edited.
- `npx tsc --noEmit`: no errors.
- `npx eslint` on the three changed frontend files: no output (clean). No frontend files changed in Phase 0.1.

### Deviations and notes
- The lead-scoring on-demand button returns a 409 with a message, not a silent skip. It is a button the user clicks, so a silent no-op would look broken. Model calls are still skipped.
- The follow-up step's backup-text behaviour is the existing fallback (it was already there for AI errors), not a new path.
- Team hub on Free still answers keyword commands. Only the plain-language AI step is skipped.
- `scale` is now blocked for owners (see section 2). Not an intended change; please confirm.
- Admin-assigned Pro/Premium workspaces cannot renew online (see section 2).
- Not done: the manual browser QA in `docs/PHASE0_1_QA.md`. Nothing committed or pushed.

### Public plan set: Starter, Pro, Premium, Premium Plus
Decided by the owner. Public price list is now four plans. Enterprise is off the list.

| Public name | Internal id | Price (monthly / yearly, ₹) | Content |
|---|---|---|---|
| Starter | `starter` | 799 / 639 | Unchanged |
| Pro | `growth` | 1,299 / 1,039 | Was Growth: same prices, quotas and features, only the name changed |
| Premium | `pro` | 2,999 / 2,399 | Was the Pro planned in Phase 0 |
| Premium Plus | `premium` | 4,999 / 3,999 | Was the Premium planned in Phase 0. Has every feature, including revenue autopilot and outcome billing |
| Enterprise | `enterprise` | — | Hidden from the public list (`is_public = false`). Existing Enterprise workspaces keep their plan |

Notes:
- **Internal ids are not renamed.** `pro` now means "Premium" and `premium` means "Premium Plus". This avoids changing any stored `plan_id` and avoids a risky id rename. Display names and everything users see are correct. Renaming the ids can be a later clean-up.
- Migration `0011_public_plan_set`: names and `is_public` flags only. Prices, quotas and features already stored are unchanged. Downgrade restores the 0010 names and flags.
- Catalogue: `growth` is named Pro; `pro` is named Premium; `premium` is named Premium Plus; `enterprise` is hidden.
- Tests updated for the new public set: public price list, billing overview, checkout of Enterprise now 403, Pro/Premium quotable by owners. Full backend suite: **217 passed**.
- Frontend fallback list (`lib/site/plans.ts`) now has Starter, Pro, Premium and Premium Plus. Admin plan filters include Pro and Premium. `tsc` and `eslint` clean.
- **Not updated (flag):** pricing page text that still says "Both plans include every feature" and "Only volume" (the FAQ). This is no longer true, because Premium and Premium Plus have more features. The `EVERY_PLAN` copy and the Premium/Premium Plus `audience` lines are drafts and need the owner's wording. `docs/PHASE0_1_QA.md` still refers to the old Pro/Premium names in places.
- Not verified in a browser; the pricing page has not been checked visually.
