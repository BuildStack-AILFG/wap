# Phase 2B: smart onboarding, industry playbooks and 2A follow-ups

Status: built on `feature/pro-phase2b` (from `feature/pro-phase2a`). Not deployed, not pushed, not merged to main.
Gate: the `playbooks` feature only. No plan id or name is checked anywhere in this phase.

## Files changed

Backend
- `backend/alembic/versions/0013_onboarding.py`: new tables `onboarding_runs`, `onboarding_items`. Head is now `0013` (single head).
- `backend/app/models/onboarding.py`, registered in `app/models/__init__.py`.
- `backend/app/services/onboarding/` (new): `__init__.py` (constants and limits), `inputs.py` (URL rules, website fetch, masking, consent-gated message sample, price-list upload), `generate.py` (resumable generation job, caps, review rules, industry change), `golive.py` (applies items through the tools executor).
- `backend/app/services/playbooks/` (new): `data.py` (8 industries, data only), `__init__.py` (flow graph builder, relative-date resolution).
- `backend/app/services/send_eligibility.py` (new): the opt-in rule for AI and approval sends.
- `backend/app/services/tools/builtin.py`: `send_broadcast` now applies the opt-in rule; new tools `list_segments`, `preview_segment`, `create_segment`, `get_ai_agent_settings`, `update_ai_agent_settings`, `add_knowledge_text`, `create_broadcast_draft`, `create_automation_draft`, `create_template_draft`.
- `backend/app/api/onboarding.py` (new routes, all behind `require_feature("playbooks")` and `require_manager`), registered in `app/main.py`.
- `backend/app/services/scheduler.py`: one onboarding step per active run on each tick (`stats["onboarding_steps"]`).
- Tests: `tests/test_phase2b_part0.py` (15), `tests/test_phase2b_onboarding.py` (20), changes to `tests/conftest.py`, `tests/test_team_hub.py`, `tests/test_phase1.py`, `tests/test_phase2a.py` (see Deviations).

Frontend
- `frontend/src/app/dashboard/onboarding/page.tsx` (new summary page).
- `frontend/src/lib/api.ts`: onboarding client appended.
- `frontend/src/components/dashboard/UpgradeGate.tsx`: route `/dashboard/onboarding` requires `playbooks`.
- `frontend/src/components/dashboard/navConfig.ts`: "Set up with AI" nav item.

## Migration

`0013` creates:
- `onboarding_runs` (tenant, status queued|running|ready|failed|cancelled, industry, industry_suggested, consent fields, inputs JSON, progress, ai_calls_used, error, timestamps).
- `onboarding_items` (run, tenant, type, payload JSON, status, why, version, `applied_ref` JSON, updated_by, updated_at).

`applied_ref` is an addition to the spec's field list. It holds the id of the record each applied item created, which is what makes go-live idempotent.

## Playbooks

Eight industries, each with an agent goal, default tone, 3-5 owner questions, FAQ topics, 2 template drafts, 1 starter automation, 2 segments and a suggested first campaign:

| Key | Title |
|---|---|
| salon_spa | Salon & spa |
| gym_fitness | Gym & fitness |
| clinic | Clinic |
| real_estate | Real estate |
| coaching_education | Coaching & education |
| restaurant_cloud_kitchen | Restaurant & cloud kitchen |
| d2c_retail | D2C & retail |
| other | Other business |

Rules the data follows, enforced by a check run during development: template bodies pass `template_autopilot.check_draft` and `validate_template`; automations use only flow-engine node types (start, send_message, end); segment dates are written as `{"days_ago": N}` and resolved when applied.

## Consent and privacy

- Past WhatsApp chats are read only when the owner ticks the consent box. Consent, who gave it and when are stored on the run. Without consent, `sample_messages` returns before any message row is queried (tested with a spy session that fails on any query).
- Reads are limited to the last 180 days and at most 1,500 messages, most recent first.
- Every line is masked before it reaches a model: phone numbers and emails become placeholders, and known customer names become `[customer]`. Customer names are never added to prompts. Tests check that no phone number or name reaches the model payload or any stored item.
- Raw chat text is never stored. Only the model's drafts are stored, as item payloads. Website text and drafts are cleared when generation finishes.
- Website fetch: http/https only, no login details, same host only (redirects to another domain are refused), HTML only, 5 s timeout, 300 KB limit, login and password pages refused, scripts and styles stripped. Tested with a mock transport.
- Price-list upload: CSV (UTF-8, up to 500 rows, 200 KB) is accepted. Other types are rejected with a clear message.

## Generation

- A run moves through `website → suggest → sample → items`. One stage runs per scheduler tick. Each finished stage is recorded in `inputs.stages_done`, so a restart continues where it stopped (tested by starting a new session between stages).
- AI calls are capped at 3 per run (`MAX_AI_CALLS_PER_RUN`). The cap is checked before every call, and a failed or unavailable AI falls back to the owner's answers and playbook text.
- Items: FAQ (owner answer = ready; AI draft or blank = needs review), price and policy (always needs review, whatever else is true), agent settings, templates, automations, segments and first campaign (ready).
- Plan limits: automations beyond `max_automation_flows` and FAQ/price/policy beyond `max_knowledge_sources` are kept and marked "won't fit your plan". Nothing fails.
- Industry: the AI suggests one key; the owner confirms or changes it. Changing it re-runs the sample and items stages. Applied items are kept.

## Go-live

- Preconditions: run is ready, industry confirmed. "Apply everything" is refused while any price or policy item is still needs_review. "Turn on AI agent only" applies agent settings only.
- Every change goes through the tools executor: `update_ai_agent_settings`, `add_knowledge_text`, `create_segment`, `create_automation_draft`, `create_template_draft`, then `submit_template`, `create_broadcast_draft` and `send_broadcast`.
- Templates: submitting counts toward the autopilot's daily cap. If the cap is reached, the draft stays and the owner is told.
- First campaign: created as a draft, then `send_broadcast` is called. The executor makes that a pending approval, so nothing is sent without approval. If the template is not yet approved by Meta, the campaign waits.
- Idempotent: an item with `applied_ref` is skipped on a second run. A quota error marks the item "won't fit".

## Part 0 (2A follow-ups)

1. Opt-in enforcement: `send_broadcast` excludes opted-out contacts and, when `require_opt_in_for_ai_sends` is on (default on for plans with `playbooks` or `template_autopilot`), contacts without `whatsapp_opt_in`. Checked at approval time. The pending summary reads "X eligible, Y skipped (no opt-in / opted out…)". The manual broadcast route is unchanged (tested).
2. The seven tools were built with feature, role, quota and tenant-isolation checks (tested).
3. Flaky `test_followup_ai_step_runs_on_starter`. Root cause: background tasks (broadcast send loops and webhook deliveries) started by one test kept running into the next. Their messages landed in the next test's fake Meta log. The fix is an autouse fixture in `tests/conftest.py` that drains those tasks after every test. I reproduced the failure deterministically before fixing it.
4. Frozen clock: `FROZEN_NOW` and the `frozen_clock` fixture in `tests/conftest.py`, now used by the Phase 1, 2A, team-hub and new tests. `live_now()` in `test_phase1.py` was removed.

## How to test

Backend (test database only):

```
cd backend
$env:TEST_DATABASE_URL="postgresql://postgres:postgres@localhost:55432/wa_test"
$env:PYTHONIOENCODING="utf-8"
.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

Frontend: `npx tsc --noEmit` and `npx eslint src/app/dashboard/onboarding/page.tsx src/lib/api.ts src/components/dashboard/UpgradeGate.tsx src/components/dashboard/navConfig.ts` from `frontend/`.

## Test results

Full backend suite, 3 consecutive runs against the test database: **317 passed** in each run (about 2m20s each). Of these, 15 are in `test_phase2b_part0.py` and 20 in `test_phase2b_onboarding.py`.

Frontend: `npx tsc --noEmit` exit 0. `npx eslint` on the changed frontend files exit 0.

## Deviations

- **Existing test changed, with your approval:** `tests/test_team_hub.py` gained an assertion-free cleanup. A shared teardown in `tests/conftest.py` turns team-hub daily summaries off for every tenant after each test. Summaries are on by default and run on the real clock, so a later test's scheduler tick sent them into another test's fake Meta log. No assertion was changed.
- **Existing 2A test kept passing by a rule, not a change:** a broadcast with no recipient rows keeps its old total instead of failing with "no eligible". The 2A test relies on that. The "no eligible" error only applies when recipient rows exist and all are skipped.
- **Phase 1 and 2A tests** moved from a real-clock helper to the shared frozen clock. Assertions are unchanged, except two 2A expectations that were switched to frozen-date values.
- **Frozen modules:** `app.services.broadcasts` and `app.services.tools.core` are also patched by the frozen clock, because they read the date.
- **Extra tools:** `create_automation_draft` and `create_template_draft` were added to the executor, because the spec required flows and templates to go through it.
- **`applied_ref`** is an extra column (see Migration).

## Not done, or not verified

- The entry point after WhatsApp connect is not built. Only the "Set up with AI" nav item exists. The dashboard button is not built.
- PDF price lists are rejected, because no PDF text reader is installed. Adding one needs your approval (see Open questions).
- Not covered by tests: the "Tell the AI what to change" flow (propose, accept, discard), the template submit path under the daily cap, and the scheduler tick itself (tests call `run_stage` directly).
- The frontend page has not been checked in a browser. Only type checks and lint have run.
- Template limits are not checked when marking "won't fit"; only automation and knowledge limits are.

## Open questions

1. May I add a PDF text reader dependency (for example `pypdf`) so PDF price lists work?
2. Should AI-drafted FAQ answers always need review, or only price and policy as the spec states? The build marks AI-drafted FAQs needs_review, which does not block go-live.
3. Should "Apply everything" also be blocked by FAQs that still need review? The spec blocks only price and policy.
