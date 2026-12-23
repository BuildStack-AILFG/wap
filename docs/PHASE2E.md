# Phase 2E: owner answers to FAQs, copy cleanup, release plan (not deployed)

Branch: `feature/pro-phase2e`, created from `feature/pro-phase2d` (`b1cfbfe`).
Migration head: **0014** (unchanged in this phase; no new migration).
Status: committed locally only. Not pushed, deployed or merged.

## 1. Changes

### 1.1 Owner answers feed FAQs (design decision approved)

- **Data.** Every FAQ topic in the 8 playbooks is now an object: `{"topic": "...", "answer_key": "..."}`. The key is optional. It names one of the owner's five answer fields: `services`, `hours`, `policy`, `offers`, `prices`. A topic with no fitting field has no key. Mapping (each key used at most once per playbook):

  | Playbook | Topic → answer key |
  |----------|--------------------|
  | salon_spa | services and prices → services; booking and walk-ins → (none); timings → hours; products used → (none) |
  | gym_fitness | membership plans and prices → prices; trial passes → offers; class timetable → hours; freeze and refund rules → policy |
  | clinic | doctors and departments → services; fees and payment → prices; timings → hours; preparation and rescheduling → (none) |
  | real_estate | localities and listings → services; pricing and offers → prices; site visits → (none); documents and brokerage → policy |
  | coaching_education | courses and batches → services; fees and instalments → prices; demo classes → offers; refund and deferral → policy |
  | restaurant_cloud_kitchen | menu and prices → prices; delivery areas → (none); hours and bookings → hours; deals and combos → offers |
  | d2c_retail | products and sizes → services; delivery times and charges → (none); returns and exchanges → policy; current offers → offers |
  | other | what you offer → services; prices → prices; timings and location → hours; refunds and cancellations → policy |

- **Ready FAQ from the owner's text.** In `_stage_items`, a topic whose `answer_key` has an owner answer becomes a `faq` item with status `ready` and the owner's text. The "why" says "From your answer.". No AI call is made for it.
- **One AI call for the rest, with the owner's answers as context.** `_stage_sample` drafts only the topics that the owner did not answer, in one capped call. Every owner answer is passed in the prompt, masked with the existing `mask_text` (phone numbers and emails are replaced with `[number]` and `[email]`). The prompt tells the model to keep its answers consistent with the owner's words. AI drafts stay `needs_review`.
- **No owner answer → existing behaviour.** A topic with no owner answer is drafted by AI as before. If the AI fails, the O5 retry item is created.
- **Helper.** `playbooks.faq_topic_names(pb)` returns the topic names. Three existing tests that used the topic list were updated to use it (see section 2). Their behaviour is unchanged.

### 1.2 Copy: every "every feature" claim removed

Repo-wide search for "every feature" and "all features" in `frontend/` and `backend/app/`. Changes:

| File | Before | After |
|------|--------|-------|
| `components/landing/ValueStrip.tsx` | Title "Every feature on every paid plan"; body "AI agent, follow-ups, lead scoring, flows and integrations. Plans differ only in volume." | Title "The core product on every paid plan"; body "Shared inbox, broadcasts, chatbots and an AI agent. Higher plans add AI business automation and more volume." (matches the O7 Starter line) |
| `components/landing/ValueStrip.tsx` | Heading "Everything included. Nothing to set up for weeks." | "The core product, nothing to set up for weeks." |
| `components/sales/BillingTab.tsx` (free state) | "Upgrade to unlock every feature" | "Upgrade to unlock more volume and AI features" |
| `components/sales/BillingTab.tsx` (plan card) | "Every feature included" | "Core product included" |
| `components/site/PricingTable.tsx` (fallback lead) | "Everything included" | "Core product included" (the four plans already have their own O7 lead lines) |
| `app/(site)/features/page.tsx` | "Every feature works together, on the official…" | "All the parts work together, on the official…" |
| `components/dashboard/TopBar.tsx` (free banner) | "…unlock more contacts, campaigns and every feature." | "…unlock more contacts, campaigns and AI features." |
| `lib/site/docs.ts` | "…limits suited to trying every feature." | "…limits suited to trying the product." |
| `lib/site/help.ts` | "…limits that are enough to try every feature." | "…limits that are enough to try the product." |
| `backend/app/services/plan_catalog.py` (module docstring) | "Every paid plan unlocks every feature and differs only in volume…" (no longer true) | "Each higher paid plan keeps what the lower plans include and adds volume and some extra features (gated by feature keys)…" |

Left unchanged on purpose: `backend/app/services/plan_catalog.py` line 98 comment "Gets every feature." (accurate for Premium Plus, an internal comment); test-only comments in `backend/tests/conftest.py`, `backend/pytest.ini` and `backend/tests/test_plan_gating.py`; the historical records `docs/PHASE0_1_QA.md`, `docs/PHASE0_PRO_PREMIUM.md`, `docs/PHASE2D.md`. These are records of what was true at the time, not public copy.

### 1.3 Team hub test uses a fixed clock

`tests/test_team_hub.py::test_today_list_open_task_mark_done_and_note` now requests the shared `frozen_clock` fixture (10:00 Friday, Asia/Kolkata). The due time is `frozen_clock + 30 minutes`, so it is always due today. The `team_hub` module is already in the frozen set. The assertions are unchanged. The now-unused `datetime` and `timezone` imports were removed.

### 1.4 Empty-audience campaign waits for contacts

- **Backend.** In `golive._campaign`, when the broadcast draft is refused because the audience has no eligible contacts (`invalid_audience` with the audience message), the item is marked `waiting` with `applied_ref = {"waiting_kind": "contacts", "segment_id": ..., "segment": ...}`. It is no longer a failure. Nothing is sent. The refused draft is rolled back by the tool's savepoint, so no empty broadcast is left behind. A re-run of go-live (`apply` already includes waiting items) tries again.
- **Onboarding page.** The first-campaign badge reads "Waiting for contacts". The card shows the exact text "Waiting for contacts — add contacts to this segment or change the audience" with a link.
- **AI actions page.** A "First campaign on hold" card lists the waiting campaigns with the same text and link. It reads the onboarding run only when the workspace has the `playbooks` feature and the user is a manager (no gated call otherwise; checked in QA).
- **Shared helper.** `frontend/src/lib/onboardingWait.ts` holds the text, the `waitingForContacts` check, and the link target (the segments list when the campaign has a segment, otherwise the contacts list).

### 1.5 Release documents

- `docs/RELEASE_PLAN.md`: deploy order (backup, `alembic upgrade head` to 0014, backend, frontend) with stop conditions; environment variables and the platform setting `onboarding_ai_calls_per_run`; staging-copy verification of the migration; rollback plan (restore backup preferred; downgrade to 0013 is data-safe); smoke-test checklist for every plan; the Growth to Pro customer notice (email and WhatsApp text).
- `docs/STAGING_SANDBOX_TESTS.md`: real sandbox test plan for staging: Meta test number and real webhooks; coexistence onboarding; Embedded Signup redirect; owner briefing with an approved template; Razorpay test-mode payment links, plan checkout and renewal (including hidden-plan renewal); a real AI key for onboarding and autopilot (including the waiting-for-contacts state); template autopilot ask and auto with a deliberately rejected template.

## 2. Tests

### Backend, automated, `wa_test` only

- `tests/test_phase2e.py` (new), 5 tests:
  - `test_every_playbook_maps_its_faq_topics_to_valid_owner_keys`: 8 playbooks, 4 topics each, keys are valid owner fields, no key used twice.
  - `test_mapped_owner_answer_becomes_a_ready_faq_with_the_owners_text`: a clinic answer for `services` makes "doctors and departments" a `ready` FAQ with the owner's exact text, and the AI prompt does not include that topic.
  - `test_unmapped_topic_is_drafted_by_ai_with_masked_owner_answers_in_the_prompt`: one AI call; the owner's answer is in the prompt; the phone number and email are masked; the unmapped topic is `needs_review`.
  - `test_no_owner_answers_keeps_the_existing_behaviour`: with no owner answers, all topics are AI drafts, all `needs_review`.
  - `test_empty_audience_campaign_waits_for_contacts_and_never_sends`: `waiting` with `waiting_kind: contacts`, no broadcast row, no approval; after a contact fits and go-live runs again, `applied` with exactly one pending approval.
- Updated to use `faq_topic_names`: `tests/test_phase2b_onboarding.py`, `tests/test_phase2c_part1.py`, `tests/test_phase2d.py` (three call sites). No assertion changed.
- `tests/test_team_hub.py`: fixed-clock change (section 1.3).
- **Full backend suite, three consecutive runs on `wa_test`: 359 passed, 0 failed, 0 SQLAlchemy warnings in each run.** Run 3 took 24 minutes of wall-clock time (the first two took about 4.5 minutes each); the test count and results were the same.

### Frontend

- `npx tsc --noEmit`: no errors.
- `npx eslint` on every changed frontend file: no errors.

### Browser QA, `wa_qa` only

The database was rebuilt from scratch (drop, create, `alembic upgrade head` to 0014, `seed_plans.py`, `seed_qa.py`), then the scripts were run in this order, on the Phase 2E backend:

| Script | Result |
|--------|--------|
| `onboarding.mjs` | 22/22 |
| `golive.mjs` | 9/9 |
| `flows.mjs` | 54/54 |
| `phase2d.mjs` | 27/27 |
| `phase2e.mjs` (new) | 8/8 |

`phase2e.mjs` covers:
- Homepage shows "The core product on every paid plan" and no "every feature" text. Screenshot `docs/qa/phase2e/homepage-value-strip.png`.
- Pro workspace, onboarding page: badge "Waiting for contacts", the full sentence and the "Open contacts" link. Screenshot `docs/qa/phase2e/onboarding-waiting-for-contacts.png`.
- Pro workspace, AI actions page: "First campaign on hold" card with the same sentence. Screenshot `docs/qa/phase2e/ai-actions-waiting-for-contacts.png`.
- Pro: no 402 responses and no console errors on these pages.
- Starter, AI actions page: no `/onboarding/` request (no gated call), no waiting card, no 402.

**How the waiting state was set for the UI check:** `phase2e.mjs` sets the Pro workspace's first campaign to `waiting` with `waiting_kind: contacts` directly in `wa_qa`. The real path (go-live with an empty audience) is covered by the backend test in section 2. The browser script checks the UI only.

**Run-order note:** a first attempt ran `phase2d.mjs` before go-live, so its O2 setup had no campaign to act on (2 checks failed). That was a mistake in the run order, not an app defect. The sequence was rerun in the order above, and every script passed.

QA mock: unchanged in this phase (the FAQ JSON mock from Phase 2D is still in use).

Result files: `docs/qa/phase2d/` (onboarding, golive, flows, phase2d) and `docs/qa/phase2e/` (phase2e-results.json and screenshots).

### Teardown (after the QA re-run)

- Backend on port 8000 (process I started): stopped (PID 23292).
- Fake Meta server on port 8099 (process I started): stopped (PID 15868).
- Container `wa-qa-db`: removed.
- Next dev server on port 3000: **left running**. It was started during the Phase 2D work, before this phase.
- Not touched: container `wa-test-pg` (the automated test database) and `wa-test-db`, and `whatsapp-automation-db` (not used by any script).

## 3. Migration

- Head: **0014** (`0014_max_templates_quota`). No new migration in this phase.
- `alembic heads` and `alembic current` on `wa_qa` after the rebuild: 0014.

## 4. Deviations

1. **FAQ mapping uses only the five owner answer fields.** The owner form has exactly those five fields (`services`, `hours`, `policy`, `offers`, `prices`). The spec allowed "a playbook-specific question key" as well. I did not add per-playbook fields, because that would change the owner form. Topics with no fitting field stay AI-drafted (for example "preparation and rescheduling", "site visits").
2. **One owner answer feeds at most one FAQ per playbook.** Where two topics fit the same field, I mapped the better fit and left the other unmapped. This avoids the same text appearing as two FAQs.
3. **Empty audience changes from failed to waiting.** Before this phase, a campaign with no eligible contacts at go-live was recorded as a failure. It now waits, as the spec asked. This is a behaviour change for owners who saw the failure message.
4. **The segment link goes to the segments list.** The segments page has no URL for a single segment, so the link cannot open that segment directly. The contacts link is used for campaigns with no segment.
5. **Copy changes beyond the listed pages.** The spec named `ValueStrip.tsx`, the BillingTab, `help.ts` and `docs.ts`. I also changed the features page, the top bar, the pricing fallback and the plan-catalog docstring, because they had the same claim (section 1.2).
6. **The release plan's downgrade has no refusal rule.** Migration 0014's downgrade always runs. It only removes the `max_templates` key, and the old code does not read that key, so there is nothing to refuse. The release plan says so and recommends restoring the backup as the preferred rollback.
7. **The Next dev server was not stopped.** The instruction said to leave it if it was started before this work. It was started during Phase 2D, so it is still running.
8. **The waiting state in the UI check was set by SQL** (section 2). The backend test covers the real path.

## 5. Open items

1. **Owner answer with an empty field.** If the owner leaves a mapped field blank, that topic is AI-drafted (correct), but there is no owner-side prompt to fill the field in. A design question for later.
2. **No deep link to one segment.** The waiting campaign's link goes to the segments list (deviation 4). A per-segment route would need a small frontend change.
3. **Historical records still say "every feature".** `docs/PHASE0_1_QA.md`, `docs/PHASE0_PRO_PREMIUM.md` and `docs/PHASE2D.md` describe the old copy as it was. They are records, so they were not edited.
4. **Test-only comments.** `backend/tests/conftest.py`, `backend/pytest.ini` and `backend/tests/test_plan_gating.py` use "every feature" as an internal term. Not public copy.
5. **Full-suite run time.** The third run took 24 minutes against about 4.5 for the first two. The results were the same. The cause is not known; it may be machine load. Worth watching in CI.
6. **Team hub test.** It now uses the frozen clock and passes. The other tests in the file were not reviewed for clock use.
7. **GitHub push returns 403** for account `himanshu2212singh`. Unresolved from earlier phases. Nothing has been pushed.
8. **Staging sandbox tests and the release plan have not been run.** They are written for you to run on a real staging deployment. Nothing in them has been executed against real Meta, Razorpay or AI services.

## 6. Not done in this phase (by instruction)

- No push, deploy or merge.
- No change to plan prices or existing quotas.
- No change to whatsapp-automation-db or any remote database.
