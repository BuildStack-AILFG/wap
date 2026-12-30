# TalkForGrow status report (read-only audit)

Written 2026-12-30 from the repository as it stands. No code, tests, migrations or branches were changed for this report. Nothing was pushed, deployed or merged. Every claim cites the file, function or test that shows it. Anything not checked is marked **unverified**.

---

## 1. Git state

### Branches

| Branch | Commit | Notes |
|---|---|---|
| `release/pro-aaas` | `244ac1a` | Checked out. Phase 0 → 3B chain plus the 3B.1 WIP commit. Not containing `origin/main`. |
| `hotfix/followup-on-conflict` | `56c7109` | From `origin/main` (`998e356`). Committed, not pushed. Worktree at `C:\talkforgrow\wap-hotfix`. |
| `feature/pro-phase1` … `feature/pro-phase3b` | `4c389cc` … `20c90b1` | Phase chain. Each is an ancestor of `release/pro-aaas`. |
| `feature/pro-premium-foundation` | `217b240` | Phase 0 base. |
| `main` | `6f8eaac` | One commit behind `origin/main`. `origin/main` has `998e356` that `main` lacks. |
| `origin/main` | `998e356` | "Reuse a disconnected WhatsApp number instead of rejecting reconnect". Also `fix/reuse-disconnected-whatsapp` locally. |

Checked: `origin/main` is **not** an ancestor of `release/pro-aaas`. `hotfix/followup-on-conflict` is based on `origin/main`.

### `git log --oneline -15` on `release/pro-aaas`

```
244ac1a WIP: 3B.1 fixes (lock guard, review template draft, private-feedback payload, voice banner, coach tz)
20c90b1 Phase 3B: voice notes, review engine, AI coach + 3A follow-ups (not deployed)
e9a4a50 Phase 3A: revenue autopilot (not deployed)
1648f56 Phase 2E: owner answers to FAQs, copy cleanup, release plan (not deployed)
b1cfbfe Phase 2D: decisions + pre-release fixes (not deployed)
4e758fa Phase 2C: onboarding entry points, review rules, PDF lists, tests, end-to-end QA (not deployed)
30fb0e7 Phase 2B: smart onboarding + industry playbooks + 2A follow-ups (not deployed)
c87b03a Phase 2A: AI tools layer + template autopilot (not deployed)
4c389cc Phase 1 + 1.1: owner WhatsApp briefing + ROI dashboard (not deployed)
217b240 Phase 0 + 0.1: Pro/Premium foundation, AI gates on Free, hidden-plan purchase guard, frozen migration 0004 (not deployed)
6f8eaac Remove floating Send Hi button
9c24e57 Landing page: Send Hi pill without icon; reveal replays on scroll
1840e85 Landing page: scroll reveal animations
1a3862f Landing page: photos, WhatsApp CTA and Meta Tech Provider strip
84fa11e Phones: full-width notification panel and collapsible menu groups
```

### `git status` on `release/pro-aaas` (uncommitted)

```
 M backend/app/services/followups.py       # literal ON CONFLICT predicate (same fix as the hotfix)
 M backend/tests/conftest.py               # lock guard, index check, gated diagnostics
 M backend/tests/test_billing_pipeline.py  # opt-in isolated_open_payment_links fixture
 M backend/tests/test_followups.py         # regression test; cleanup rolls back before RESET
 M backend/tests/test_phase2d.py           # poller test scoped to its own links
```

Also in this session's worktree, not part of the release commit: `docs/STATUS_REPORT.md` (this file).

### Alembic

`cd backend && alembic heads` → **`0016 (head)`**. Single head. Confirmed in this audit.

### 8-run gate on the fixed code

Source: `scratchpad/loop8/runs.txt`. Five normal-order runs, three reverse-order runs. Run on the release working tree (including the uncommitted fixes above).

| Run | Order | Start (UTC) | End (UTC) | Result |
|---|---|---|---|---|
| normal1 | normal | 2026-12-27T19:49:03Z | 19:53:00Z | exit 0, 462 passed |
| normal2 | normal | 19:53:00Z | 19:57:01Z | exit 0, 462 passed |
| normal3 | normal | 19:57:01Z | 20:00:56Z | exit 0, 462 passed |
| normal4 | normal | 20:00:56Z | 20:04:49Z | exit 0, 462 passed |
| normal5 | normal | 20:04:49Z | 20:08:50Z | exit 0, 462 passed |
| reverse1 | reverse | 20:08:50Z | 20:13:41Z | exit 0, 462 passed |
| reverse2 | reverse | 20:13:41Z | 20:18:31Z | exit 0, 462 passed |
| reverse3 | reverse | 20:18:31Z | 20:23:25Z | exit 0, 462 passed |

Runs are sequential; no overlap. **Gate met: yes**, with caveats: the code was uncommitted, and the runs were on `wa_test` with the lock guard in `backend/tests/conftest.py`.

Earlier loop (old code, stopped by me before it finished): run 1 passed; runs 1–2 of the earlier loop had `test_phase2d` failures (scoped in the fix above). Those results do not count toward the gate.

### Hotfix

- **On its own branch from `origin/main`:** yes. `hotfix/followup-on-conflict` at `56c7109`, parent `998e356`.
- **Changed files:** `backend/app/services/followups.py`, `backend/tests/test_followups.py`, `backend/tests/test_team_hub.py` (3 files, 38 insertions, 3 deletions). The spec said 2 files; the third is the team hub clock fix you approved.
- **Regression proof with error text captured:** yes. Fix reverted → `1 failed`, error:
  `asyncpg.exceptions.InvalidColumnReferenceError: there is no unique or exclusion constraint matching the ON CONFLICT specification`.
  Fix restored → `1 passed`. Logs: `scratchpad/hotfix_proof_reverted.log`, `scratchpad/hotfix_proof_fixed.log`.
- **Full backend suite on the hotfix:** 2 runs, `187 passed` each (`2026-12-30T11:32:26Z`–`11:34:07Z`, `11:34:07Z`–`11:35:55Z`).
- **Docs:** `docs/HOTFIX_FOLLOWUP_ON_CONFLICT.md` written in the hotfix worktree, **uncommitted**.
- **Pushed or deployed:** no.

---

## 2. Feature inventory (Phase 0 → 3B + 3B.1)

Plan display names: internal id `growth` shows as **Pro**; `pro` shows as **Premium**; `premium` shows as **Premium Plus** (`backend/app/services/plan_catalog.py:105`). Internal ids are unchanged, so "Pro" below means id `growth` and "Premium" means id `pro`.

"Browser QA" means a result file or screenshot in `docs/qa/`. Status is my judgement from the evidence cited.

| Feature | Feature key | ON for (internal id) | Main files | Tests | Browser QA | Status |
|---|---|---|---|---|---|---|
| Plan catalogue, Growth → "Pro" rename | (plans, not a key) | all paid tiers | `backend/app/services/plan_catalog.py` | `tests/test_plans_admin.py`, `tests/test_plan_gating.py` | Y — `docs/qa/phase2d/pricing.png` | working |
| Entitlements and quotas | `FEATURES` dict in plan_catalog; quotas in `PRO_QUOTAS`/`PREMIUM_QUOTAS` | per plan (table below) | `backend/app/services/entitlements.py`, `backend/app/services/quotas.py` | `tests/test_plan_gating.py`, `tests/test_phase0_1.py` | Y — `docs/qa/phase2d/{starter,growth,pro,premium}/` | working |
| ROI dashboard | `roi_dashboard` | `pro`, `premium` | `backend/app/services/roi.py` | `tests/test_phase1.py`, `tests/test_phase2a.py`, `tests/test_phase3a.py` | Y — `docs/qa/phase2d/roi.png` | working |
| Owner WhatsApp morning briefing | `owner_briefing` | `pro`, `premium` | `backend/app/services/briefing.py` (`send_due`), scheduler job `owner_briefings` in `backend/app/services/scheduler.py` | `tests/test_phase1.py`, `tests/test_plan_gating.py` | partial — `docs/qa/phase2d/briefing-opt-in-refused.png` | partial: sends are blocked until the platform template is approved (`briefing.py:119`, `config.py:110` default `False`) |
| Template autopilot | `template_autopilot` | `pro`, `premium` | `backend/app/services/template_autopilot.py` (`MAX_PER_TENANT_PER_DAY`, `TRANSACTIONAL` regex line 35) | `tests/test_phase2a.py`, `tests/test_phase2c_part1.py`, `tests/test_plan_gating.py` | Y — `docs/qa/phase2d/ai-actions-after-template-approval.png` | working |
| Tools executor and approvals | (no key; uses plan gates) | all with AI | `backend/app/services/tools/core.py`, `backend/app/services/tools/builtin.py`, `backend/app/api/ai_actions.py` (`/ai-actions/{id}/approve`, `/reject`) | `tests/test_phase2a.py`, `tests/test_platform.py`, `tests/test_phase2d.py` | Y — `docs/qa/phase2d/`, `docs/qa/phase2e/ai-actions-waiting-for-contacts.png` | working |
| Smart onboarding (chat/website → AI draft → editable summary → go-live) | `playbooks` (for the industry set) | `pro`, `premium` | `backend/app/services/onboarding/{generate,inputs,golive}.py`, `backend/app/api/onboarding.py` | `tests/test_phase2b_onboarding.py`, `tests/test_phase2c_part1.py`, `tests/test_phase2d.py`, `tests/test_phase2e.py` | Y — `docs/qa/phase2c/onboarding-checks.json`, `docs/qa/phase2e/onboarding-waiting-for-contacts.png` | working for the flow in tests and QA; website fetch **unverified** |
| Playbooks (8 industries) | `playbooks` | `pro`, `premium` | `backend/app/services/playbooks/data.py` (`INDUSTRIES`, `PLAYBOOKS`) | `tests/test_phase2b_onboarding.py`, `tests/test_phase2d.py` | Y — `docs/qa/phase2c/flows-checks.json` | working |
| Send eligibility / opt-in | setting `require_opt_in_for_ai_sends` | on for plans with `playbooks` or `template_autopilot` | `backend/app/services/send_eligibility.py` | `tests/test_phase2b_part0.py`, `tests/test_phase3a.py`, `tests/test_phase1.py`, `tests/test_plan_gating.py` | Y — `docs/qa/phase2d/briefing-opt-in-refused.png` | working |
| Revenue autopilot (4 revenue plays + review request; standing authorization; first-batch review; Pause all) | `revenue_autopilot` (play `review_request` also needs `review_engine`) | `premium` only (Premium Plus) | `backend/app/services/revenue_autopilot/{engine,plays,tool,__init__}.py`, `backend/app/api/revenue_autopilot.py` | `tests/test_phase3a.py`, `tests/test_phase3b_reviews.py`, `tests/test_plan_gating.py` | Y — `docs/qa/phase3a/01-overview.png` … `09-pro-gate.png` | working |
| Voice notes (transcription, quota) | `voice_notes` | `pro` (300 min/mo), `premium` (1000 min/mo) | `backend/app/services/voice.py`, `backend/app/api/voice.py` | `tests/test_phase3b_voice.py` (20 tests) | Y — `docs/qa/phase3b/01_inbox_voice_transcript.png`; `results.json` "AI replied to the transcript as text" | working |
| Voice over-limit notice (owner webhook + label + banner) | `voice_notes` | `pro`, `premium` | webhook/label in `voice.py`; banner `frontend/src/components/dashboard/VoiceLimitBanner.tsx`, mounted in `frontend/src/app/dashboard/layout.tsx`; `GET /api/voice/status` | `tests/test_phase3b_voice.py` (3 `voice/status` tests) | **not checked** — not in `docs/qa/phase3b/results.json` | partial: backend tested; banner in a browser **unverified** |
| Review engine (no review gating; template draft; Reviews card) | `review_engine` | `pro`, `premium` | `backend/app/services/review_engine.py`, `backend/app/api/review_engine.py`, `frontend/src/components/dashboard/ReviewsCard.tsx` | `tests/test_phase3b_reviews.py` | Y — `docs/qa/phase3b/02_reviews_card.png`, `results.json` "owner saves a valid Google review link" | working; Meta approval of the template is a user action |
| Private-feedback payload matching (quick-reply ID first, phrase fallback) | `review_engine` | `pro`, `premium` | `backend/app/services/review_engine.py` (`is_private_reply`), `backend/app/services/automation/dispatcher.py` (~line 151, `_private_feedback`) | `tests/test_phase3b_reviews.py` (4 private-feedback tests) | **not checked** | working in tests; browser **unverified** |
| AI coach (weekly report, accept draft FAQ) | `ai_coach` | `pro`, `premium` | `backend/app/services/ai_coach.py` (`run_due`, PII masking via `mask_text`), `backend/app/api/ai_coach.py`; scheduler job `ai_coach` | `tests/test_phase3b_coach.py`, `tests/test_plan_gating.py` | Y — `docs/qa/phase3b/03_ai_coach_report.png`, `04_ai_coach_after_accept.png`, gate screenshots 05 | working |

### Feature gates per internal plan (from `plan_catalog.py`)

| Internal id | Shown as | Voice | Review | Coach | Revenue autopilot | ROI | Briefing | Template autopilot | Playbooks | Copilot |
|---|---|---|---|---|---|---|---|---|---|---|
| `starter` | Starter | no | no | no | no | no | no | no | no | no |
| `growth` | Pro | no | no | no | no | no | no | no | no | no |
| `pro` | Premium | 300 min | yes | yes | no | yes | yes | yes | yes | yes |
| `premium` | Premium Plus | 1000 min | yes | yes | yes | yes | yes | yes | yes | yes |

Sources: `backend/app/services/plan_catalog.py` lines 105–135 and the `_PRO_FEATURES`/`_PREMIUM_FEATURES` dicts.

---

## 3. How it works end to end

### (a) Gym on Premium Plus (internal `premium`)

1. **Connect number (coexistence).** `POST /api/whatsapp/accounts/embedded` with `coexistence=true` (`backend/app/api/whatsapp.py:124`). Coexistence history and the "history declined" notice arrive through `backend/app/api/webhooks.py:59`. Live Meta behaviour: **unverified** (no live Meta call in this audit).
2. **Onboarding.** `POST /api/onboarding/runs`, then `POST /api/onboarding/runs/{id}/industry` (`backend/app/api/onboarding.py`). The industry is chosen by `backend/app/services/onboarding/generate.py` (keyword lists per industry, line ~36) or the owner. The playbook is applied from `backend/app/services/playbooks/data.py`. The owner edits the draft summary (`/suggestions/{sid}/accept|dismiss`, `/items/{id}/accept|change|discard|regenerate`). Go-live: `POST /api/onboarding/runs/{id}/go-live` → `backend/app/services/onboarding/golive.py`.
3. **AI replies.** A customer message enters `backend/app/services/whatsapp/inbound.py` (`ingest`). `backend/app/services/automation/dispatcher.py` runs in order: opt-out handling (line ~124), then "a human owns this conversation" (`inbox_status == "intervened"`, line ~164), then automations, then the AI. `backend/app/services/ai/agent.py` `build_system_prompt` (line 256) builds the prompt from the knowledge base and returns a reply plus a `handoff` flag. A handoff only adds the `needs-human` label (`dispatcher.py:325`); the AI keeps replying until someone switches the bot off.
4. **Morning briefing.** Scheduler `tick()` job `owner_briefings` (`scheduler.py`) calls `briefing.send_due`. It sends nothing until `platform_briefing_template_approved` is true (`briefing.py:119`). The template is `daily_business_summary` (`config.py:107`).
5. **Revenue autopilot sends reminders.** Scheduler job `revenue_autopilot` calls `engine.run_due` (`backend/app/services/revenue_autopilot/engine.py`, `tick` pass around line 868). Per play: scan, status sync, attribution, quality guard (RED → `paused_all`, line ~873), first-batch review, then `tools.execute(run_play)`. Each send is checked for opt-in and opt-out (`send_eligibility.py`), the 72h gap, the 24h window (`messaging.window_open`), an approved template in the right category, the play's daily cap, the monthly budget, and quiet hours (10:00–20:00 local, `revenue_autopilot/__init__.py:26`). The owner can `POST /api/revenue-autopilot/pause-all` or `POST /api/revenue-autopilot/plays/{key}/pause`.
6. **Voice note.** Audio arrives in `inbound.py` (media type `audio`, line ~90). `backend/app/services/voice.py` checks the plan feature and the monthly quota (`voice_minutes_per_month`), transcribes in memory with the workspace's own key first and the platform STT key second, and stores the transcript on the message. The AI then answers the text. Over quota: no transcription; the owner is notified by webhook and the `voice-limit` label; the banner (`GET /api/voice/status`) shows on the dashboard.
7. **Review request.** The `review_request` play runs through revenue autopilot (`plays.py:49`, needs the `review_engine` feature). The owner approves the first batch at `POST /api/review-engine/plays/review_request/approve`. The template is a MARKETING draft with the Google link as `{{2}}` and a "Tell us privately" quick reply (`review_engine.py`, `draft_template`). A private reply goes to `dispatcher._private_feedback`, which adds `needs-human` and sends nothing automatic.
8. **Weekly coach report.** Scheduler job `ai_coach` → `ai_coach.run_due` (`backend/app/services/ai_coach.py`). It masks phone numbers, emails and names before any model call (`mask_text`), groups unanswered questions, and writes a report. The owner reads it at `GET /api/ai-coach/reports/latest` and accepts a draft FAQ; acceptance goes through the tools executor and adds one knowledge source.

### (b) Clinic (same flow), and what happens when a patient asks to book

Steps 1–5 and 8 are the same, with the clinic playbook (`playbooks/data.py`, `clinic` entry): two UTILITY templates (one is `appointment_reminder`; the other was not read), the automation "Appointment request" (trigger `incoming_message`, text: "Thank you for contacting us. Tell us the doctor or department you need and we will confirm a slot."), four questions and four FAQ topics.

**What happens today when a patient asks to book an appointment:**

- The "Appointment request" automation text is sent on the `incoming_message` trigger (`dispatcher.py`, automation step).
- The AI replies from the knowledge base (`agent.py`). If it cannot answer, it sets `handoff`, and the conversation gets the `needs-human` label (`dispatcher.py:325`).
- **Where it is stored:** as chat messages in `messages` and labels on the conversation. There is no appointment table, no slot, no calendar entry. A grep of `app/models` and `app/services` finds "appointment" only in playbook text and in the template autopilot's category rule (`template_autopilot.py:35`).
- **What the owner sees:** the conversation in the inbox with the `needs-human` label and an unread count. Nothing is booked. The owner must confirm the slot by hand. Whether the automation fires once per conversation or on every message: **unverified** (the trigger is `incoming_message`; the once-only behaviour was not traced).

---

## 4. Configurability

### Playbooks (`backend/app/services/playbooks/data.py`)

Eight industries: `salon_spa`, `gym_fitness`, `clinic`, `real_estate`, `coaching_education`, `restaurant_cloud_kitchen`, `d2c_retail`, `other`.

Each playbook sets up:

| Industry | Templates (UTILITY) | Automation (trigger `incoming_message`) | Questions | FAQ topics |
|---|---|---|---|---|
| salon_spa | `appointment_confirmation`, plus one more | "Welcome and booking link" | 4 | 4 |
| gym_fitness | `trial_booked`, plus one more | "Trial pass request" | 4 | 4 |
| clinic | `appointment_reminder`, plus one more | "Appointment request" | 4 | 4 |
| real_estate | `site_visit_confirmed`, plus one more | "Enquiry qualification" | 4 | 4 |
| coaching_education | `demo_class_booked`, plus one more | "Course enquiry" | 4 | 4 |
| restaurant_cloud_kitchen | `order_received`, plus one more | "Menu and order start" | 4 | 4 |
| d2c_retail | `order_shipped`, plus one more | "Product and order help" | 4 | 4 |
| other | `enquiry_received`, plus one more | "Enquiry capture" | 4 | 4 |

Each entry also sets `title`, `goal`, `default_tone`, `segments` and `first_campaign`. Checked by listing `PLAYBOOKS` keys and per-key sizes.

### Per-business config vs code

- **Per business, no code:** AI persona, tone, language, instructions, handoff keywords (`agent.py` `connection`/`cfg`), knowledge sources, the editable onboarding summary, revenue autopilot caps, budget and quiet hours (`revenue_autopilot/__init__.py` defaults, changeable through `PUT /api/revenue-autopilot/settings`), and the `require_opt_in_for_ai_sends` setting.
- **Per plan, no code:** prices, quotas and feature switches are in `backend/app/services/plan_catalog.py` and are edited in the platform admin console after first seed.
- **Hard-coded in code:** the list of industries (`INDUSTRIES` in `data.py`); the industry keyword lists used to guess an industry (`onboarding/generate.py` ~line 36); the transactional regex that decides UTILITY vs MARKETING (`template_autopilot.py:35`); the default caps, budget and quiet hours (`revenue_autopilot/__init__.py:24–30`); the review template text (`review_engine.py`, `REVIEW_TEMPLATE_BODY`); the coach prompts.

### Adding a new industry without code

**Not possible today.** A new industry needs a new entry in `INDUSTRIES` and `PLAYBOOKS` (`playbooks/data.py`) and keywords in `onboarding/generate.py`. Both are code changes and need a deploy.

---

## 5. Meta / WhatsApp policy compliance check

Legend: **enforced** = code check, with the file cited; **prompt-only** = relies on the system prompt; **missing** = neither.

| Rule | Status | Evidence |
|---|---|---|
| AI answers only about the business; off-topic/general questions refused | **prompt-only** | `backend/app/services/ai/agent.py` `build_system_prompt` (lines 256–280): "Ground every factual claim in the knowledge below… If the knowledge doesn't cover the question, say you'll get a teammate to help and set handoff=true." No code-level topic guard found (grep for off-topic/general-knowledge terms: none). |
| Clinic: no medical advice; medicine, dosage, diagnosis questions handed to staff | **missing** | No rule in `build_system_prompt`, no clinic-specific rule in `playbooks/data.py`. Grep for medical/dosage/diagnos/prescription in `app/services/ai`, `onboarding`, `playbooks`: none in prompts. Only the generic "not covered → handoff" rule applies. |
| No selling of prescription drugs or regulated items via WhatsApp commerce | **missing** | No rule in prompts or commerce code found. `backend/app/services/commerce.py` syncs catalogue items; no regulated-item filter found (grep: none). |
| Marketing only to opted-in contacts | **enforced** | `backend/app/services/whatsapp/messaging.py:126–127` blocks marketing, broadcast and flow sends to `opted_out` contacts. `send_eligibility.py` adds the opt-in rule (`require_opt_in_for_ai_sends`) for autopilot and tools. |
| STOP / unsubscribe stops immediately | **enforced** | `backend/app/services/whatsapp/inbound.py:35` (`OPT_OUT_WORDS`), `:223–227` sets `contact.opted_out` and emits `contact_opted_out`; `dispatcher.py:124–126` replies and stops; `followups.on_inbound` stops sequences (`followups.py:135–139`). |
| Outside the 24h window: approved templates only | **enforced** | `backend/app/services/whatsapp/messaging.py:128` raises `SendBlocked` for non-template sends when `window_open` is false; `revenue_autopilot/engine.py:487` checks the window; the tools executor requires an approved template (`tools/core.py:236`). |
| Quality rating drop → autopilot pauses | **enforced** (partial) | RED → `paused_all` in the autopilot pass (`engine.py` ~line 873–876, event `autopilot_paused`); YELLOW halves caps (`engine.py:154–158`); broadcasts blocked on RED (`broadcasts.py:198`). The handler `_handle_quality` (`inbound.py:403`) only records the event and refreshes the account; the pause happens later in the autopilot pass. |
| Human handoff available; AI pauses when owner replies | **partial / gap** | Handoff exists: `needs-human` label (`dispatcher.py:325`), private feedback (`dispatcher.py:209–213`), Bot toggle (`api/inbox.py:315`). **The AI does not pause on an owner reply.** `tests/test_automation.py:90` says "only the Bot toggle does". The rule as written in the spec is not implemented. |
| Rate caps and quiet hours on autopilot sends | **enforced** | `revenue_autopilot/__init__.py:24–30` (caps, budget, quiet hours 10–20); `engine.py` checks; `template_autopilot.MAX_PER_TENANT_PER_DAY` (`ai_actions.py:107`). Manual broadcast caps: **unverified**. |
| Review engine: no review gating | **enforced by test** | `backend/app/services/review_engine.py` module docstring: "reads a rating or a reply to decide who gets the link" is forbidden; `tests/test_phase3b_reviews.py` asserts it. |
| PII masking before AI calls (coach, onboarding) | **enforced** (coach, onboarding) | `ai_coach.py:198` masks questions with `mask_text`; `onboarding/inputs.py` `mask_text`; tool args masked before saving (`models/ai_action.py:23`). Live chat replies send the customer message to the model unmasked, by design (`agent.py`). |
| Owner copilot not a general-purpose assistant on WhatsApp | **enforced** (command set) | `backend/app/services/team_hub.py` `_ask_ai_prompt` (line 343) maps messages to a fixed command list (today, overdue, upcoming, hot, deals, find, add_task, log, menu); anything else becomes `menu`. Only those commands run. |

---

## 6. Not built yet

| Item | What exists to build on | What is missing |
|---|---|---|
| Booking engine (calendar, slots, doctors/staff, reminders, Google Calendar sync) | `SalesTask` model and team hub tasks with `due_at` (`backend/app/models/sales_task.py`, `team_hub.py`); reminder templates in playbooks; scheduler jobs; the play framework (`revenue_autopilot/plays.py`) | No appointment table, slot model, staff model or calendar sync. (grep: "appointment"/"booking" only in playbook text) |
| Slot-fill / waitlist | Play framework and autopilot caps and quiet hours; `followups.py` sequences | No waitlist model; no slot model. grep for slot/waitlist: 2 files, neither a model |
| Instagram bridge | None found (grep instagram: 1 file, a plan-catalog or doc mention) | Everything |
| WhatsApp Flows | Interactive buttons (`OPTION_RULES` in `agent.py`), `flow_engine.py` (automation flows, not WhatsApp Flows) | WhatsApp Flows API: 0 files found |
| In-app voice copilot | Voice transcription (`voice.py`) and the copilot feature key (`copilot`, plan_catalog) | No in-app voice input or UI |
| Outcome billing | Feature key `outcome_billing` (on for `premium`), `plan_catalog.py` only | No billing logic; the key is set but nothing reads it (grep: 1 file) |
| Link click tracking | Outbound webhooks (`outbound_webhooks.py`), payment links (`payment_links.py`) | No click tracking for links sent in messages (grep "click": matches are UI/analytics text, not tracking) |

---

## 7. Risks and open items

### Known bugs

1. **Follow-up enrollment `ON CONFLICT` bug on `origin/main`.** `origin/main` has the bound-parameter predicate in `backend/app/services/followups.py:99`, introduced in `cadc904`. Under a generic plan the insert fails with `InvalidColumnReferenceError`. **Production risk:** live wherever `origin/main` is deployed. Whether it is deployed: **unverified** (nothing in git says so). The hotfix (`hotfix/followup-on-conflict`, `56c7109`) fixes it. Production logs to search: SQLSTATE `42P10` / `InvalidColumnReferenceError`, on `POST /api/followups/{id}/enroll` and in scheduler logs (`docs/HOTFIX_FOLLOWUP_ON_CONFLICT.md`).
2. **Daily summary hour 0 becomes 9.** `backend/app/services/team_hub.py:79`: `int(cfg.get("summary_hour", 9) or 9)`. A summary hour of 0 (midnight) becomes 9 a.m. Not fixed in the hotfix (out of scope). Affects any tenant that sets midnight.
3. **AI does not pause when the owner replies.** Covered in section 5. Product gap.
4. **Test isolation (fixed on release, uncommitted).** Payment-link poller tests counted other tests' open links. Fixed with the opt-in `isolated_open_payment_links` fixture (`backend/tests/conftest.py`) and scoped assertions in `test_phase2d.py` and `test_billing_pipeline.py`.
5. **Team hub test clock dependence (fixed in hotfix and release).** `test_daily_summary_only_inside_the_window` fails depending on the time of day (see bug 2). Fixed by patching `team_hub.utcnow` in the test.

### Flaky tests

- **Index loss, run 3 (earlier).** Root cause was bug 1 under generic plans, not a missing index. Fixed on release; the 8-run gate passed.
- **Test database overlap.** A second pytest session on `wa_test` is refused by the advisory lock in `conftest.py` (release branch only; **not on `origin/main`**, which has no lock).
- **Docker.** The engine stopped twice during this work, which stopped `wa-test-pg`. Restarted by hand. Not a code flake, but a run can fail if it happens mid-run.
- **Current flakes:** none seen in the 8-run gate or the hotfix runs.

### Verified only by tests (not in a browser)

- Private-feedback payload matching (section 2 row).
- Voice over-limit banner in the dashboard (no browser result).
- Revenue autopilot's quality guard and quiet hours (tests and screenshots of overview only).
- Coexistence connect flow: no live Meta call.
- Website import in onboarding: **unverified**.

### Environment variables needed for staging

From `backend/app/core/config.py`:

- Core: `DATABASE_URL`, `DATABASE_URL_SYNC`, `JWT_SECRET`, `REFRESH_TOKEN_SECRET`, `ENCRYPTION_KEY`, `PUBLIC_BASE_URL`, `FRONTEND_URL`, `CORS_ORIGINS`, `CORS_ORIGIN_REGEX`, `PLATFORM_ADMIN_EMAILS`, `ENVIRONMENT`.
- Meta: `META_APP_ID`, `META_APP_SECRET`, `META_CONFIG_ID`, `META_WEBHOOK_VERIFY_TOKEN`, `GRAPH_API_BASE`, `GRAPH_API_VERSION`.
- Platform WhatsApp (owner briefing and platform sends): `PLATFORM_WA_PHONE_NUMBER_ID`, `PLATFORM_WA_ACCESS_TOKEN`, `PLATFORM_BRIEFING_TEMPLATE_NAME` (default `daily_business_summary`), `PLATFORM_BRIEFING_TEMPLATE_LANGUAGE`, `PLATFORM_BRIEFING_TEMPLATE_APPROVED` (default `false`).
- AI: `ANTHROPIC_API_KEY`, `ANTHROPIC_API_BASE`, `AI_MODEL`, `OPENAI_API_BASE`, `XAI_API_BASE`, `GROQ_API_BASE`, `AI_GATEWAY_API_BASE`, `AI_GATEWAY_API_KEY`, `AI_GATEWAY_MODEL`.
- Speech-to-text (voice notes): `STT_PLATFORM_PROVIDER` (default `openai`), `STT_PLATFORM_API_KEY`, `STT_OPENAI_MODEL` (default `whisper-1`), `STT_GROQ_MODEL` (default `whisper-large-v3-turbo`).
- Payments: `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`, `RAZORPAY_API_BASE`, `BILLING_CURRENCY`, `GST_PERCENT`, `COMPANY_*`.
- Email: `RESEND_API_KEY`, `SMTP_*`, `EMAIL_FROM`, `CONTACT_NOTIFY_EMAIL`.
- Scheduler: `SCHEDULER_ENABLED`, `SCHEDULER_INTERVAL_SECONDS`, `BROADCAST_SEND_DELAY_MS`.

Exact staging values: **not in this audit** (not read).

### User actions needed (outside the code)

- **GitHub write access** to `BuildStack-AILFG/wap` for pushing branches (the hotfix and release are not pushed).
- **Submit `daily_business_summary`** as a Meta UTILITY template and get it approved, then set `PLATFORM_BRIEFING_TEMPLATE_APPROVED=true`. Until then the briefing sends nothing.
- **Submit the review and autopilot templates** for Meta approval (the review template is a draft; the play does not start until approved).
- **Meta public_profile review** for the app.
- **Privacy policy update** to cover the speech-to-text sub-processor (OpenAI or Groq, with the voice note audio sent for transcription).
- **Decision on the AI-pause-on-owner-reply gap** (section 5): implement it or document it as the Bot-toggle behaviour.
- **Decision on the daily summary hour 0 bug** (section 7.2).
- **Deploy decision for the hotfix** and whether `origin/main` is currently deployed.

---

## Summary

1. Branches: `release/pro-aaas` at `244ac1a` (uncommitted fixes; not merged with `origin/main`); `hotfix/followup-on-conflict` at `56c7109`, from `origin/main`.
2. Alembic: single head `0016`.
3. 8-run gate on fixed code: 8 of 8 green, 462 tests each, sequential, no overlap. Gate met: yes (on uncommitted code).
4. Hotfix: own branch from `origin/main`; regression fails with `InvalidColumnReferenceError` when reverted and passes when restored; suite 187 passed twice.
5. Production risk: `origin/main` has the `ON CONFLICT` bug in `followups.py:99`; deployment status unverified.
6. Features: 15 rows; all core flows have tests; browser QA covers Phase 2C–3B except the voice over-limit banner and private-feedback matching.
7. Compliance: STOP, 24h window, quality pause and marketing opt-in are enforced in code; medical and prescription rules are missing; business-only is prompt-only.
8. Gap: the AI does not pause when the owner replies (by design, `test_automation.py:90`), which conflicts with the spec.
9. Not built: booking engine, slots and waitlist, Instagram, WhatsApp Flows, in-app voice copilot, outcome billing, link click tracking.
10. User actions: GitHub write access, briefing template approval, review and autopilot template submissions, Meta public_profile review, privacy policy update (speech-to-text sub-processor).
