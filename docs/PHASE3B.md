# Phase 3B: voice notes, review engine, AI coach, and 3A follow-ups (not deployed)

Branch `feature/pro-phase3b` (from `feature/pro-phase3a`). Local only: not pushed, not deployed, not merged to `main`.
Migration **0016** (`0016_phase3b_voice_review_coach`, down_revision `0015`). Single head: **0016**.

Hard rules kept: no push, no deploy, no merge. Automated tests ran only on `wa-test-pg` (localhost:55432, db `wa_test`). Browser QA ran only on a freshly built `wa-qa-db` (localhost:55433, db `wa_qa`). Pricing, quotas, plan names and visibility are unchanged. The three new feature keys are on for `pro` and `premium` and explicitly off for every other plan.

---

## 1. Part 0: Phase 3A follow-ups

### 0.1 Lead follow-up: default quiet period and the second follow-up

- Default quiet threshold changed from 24 h to **4 h** (`app/services/revenue_autopilot/plays.py`, lead_followup `quiet_hours: 4`).
- The first follow-up is written by the AI and goes inside the 24-hour customer-service window.
- The second follow-up, after the window closes, uses the approved **MARKETING** template. The engine (`app/services/revenue_autopilot/engine.py`, `_followed_since_inbound`) counts only follow-ups sent after the customer's last message, so a new customer message starts the count again.
- Caps are unchanged: at most 2 follow-ups per contact in 14 days.
- **Finding:** the global 72-hour contact gap means that in practice the second follow-up is **always** the template. The AI second message can only fire when the 72-hour gap has passed while the window is still open, which the 4-hour trigger cannot produce. The rule is implemented and tested as specified, but it is rarely the path taken. See open questions.

Tests (`tests/test_phase3a.py`, appended): `test_lead_followup_default_quiet_period_is_4_hours`, `test_lead_second_follow_up_is_the_template_once_the_window_has_closed`, `test_followed_since_inbound_only_counts_follow_ups_after_the_last_message`.

### 0.2 First-batch review decided while "Pause all" is on

- A review created while "Pause all" is on stays **pending** and is shown again after unpausing.
- A decision made while paused is refused at the route (`app/api/revenue_autopilot.py`, `_refuse_while_paused`, 409 `autopilot_paused`), so the review stays pending instead of being decided and lost.
- The review list now includes the `run_review_request` tool as well as `run_play`.

Tests: `test_a_review_decided_while_paused_stays_pending_and_shows_again`, `test_a_review_created_while_paused_is_pending_until_unpaused`.

### 0.3 Regression proof: `core.approve` MissingGreenlet

**Bug.** `app/services/tools/core.py` `approve()` loaded the pending row, marked it approved and committed, then ran the tool. The executor's ToolError and refusal path rolls back, which expires loaded ORM rows. After that, `approve()` read `row.args` and `row.id` from an expired row, which raises `MissingGreenlet` in async code.

**Fix (kept in the tree).** Copy the id and args into local variables before the commit, and re-read the row by id after the run:

```python
row_id, raw_args = row.id, row.args or {}
row.status = "approved"
await _commit(db, tenant)
result = await _run(db, tenant, actor, spec, args, raw_args, approval_id=approval_id)
row = await db.get(AiPendingAction, row_id)
```

**Proof.** The regression test is `test_approving_a_run_play_review_that_is_refused_does_not_break` (a run_play review whose send is refused, approved through `approve_tool`). The first version of the test (an approved send that succeeds) did **not** reproduce the bug, so it was replaced. The replacement reproduces it. Steps: revert only the fix in `core.py`, run the test, restore the fix, run the test again. `core.py` is unchanged in the working tree (`git diff -- backend/app/services/tools/core.py` is empty), so the reverted state is not committed.

Output with the fix **reverted** (log `scratchpad/p3b_regression_FAIL.log`):

```
E   sqlalchemy.exc.MissingGreenlet: greenlet_spawn has not been called; can't call await_only() here. Was IO attempted in an unexpected place? (Background on this error at: https://sqlalche.me/e/20/xd2s)
FAILED tests/test_phase3a.py::test_approving_a_run_play_review_that_is_refused_does_not_break
1 failed in 3.29s
```

Output with the fix **restored** (log `scratchpad/p3b_regression_PASS.log`):

```
.                                                                        [100%]
1 passed in 2.55s
```

Why the route guard alone is not enough: the paused path (0.2) stops paused reviews before `core.approve`, so a paused decision cannot reach the bug. The bug is reachable only through the refused-send path, which is why the regression test uses a refused send.

---

## 2. Data and migration 0016

Migration 0016 is additive, and `alembic downgrade 0015` then `upgrade head` was verified on `wa_qa`.

| Change | Detail |
|---|---|
| `plans.features` | Adds `voice_notes`, `review_engine`, `ai_coach`: true for `pro` and `premium`, false for every other plan. Only where the key is missing, so existing values win. |
| `plans.quotas` | Adds `voice_minutes_per_month`: pro 300, premium 1000, others 0. Only where missing. |
| `messages` | Adds `transcript` (Text, nullable) and `transcript_lang` (String 16, nullable). |
| `coach_reports` | id, tenant_id (FK, cascade), week_start (Date), data (JSON), created_at. Unique (tenant_id, week_start). |
| `coach_suggestions` | id, tenant_id, report_id (FK), payload (JSON), status (default `draft`), decided_by (FK users), decided_at, created_at, updated_at. |

Downgrade: removes the two transcript columns (**transcripts are lost**), drops both coach tables (**reports and suggestions are lost**), and removes the quota and the three feature keys.

Tenant settings used (no migration needed, JSON in `tenants.settings`):
- `review_engine.google_review_url`: the owner's validated review link.
- `voice_usage`: seconds used per month, keyed `YYYY-MM`.
- `voice.language`: optional language hint, `hi` or `en`.

Plan catalogue: `app/services/plan_catalog.py` keeps existing plan prices, quotas, names and visibility unchanged. The snapshot test excludes only the new voice quota key.

---

## 3. Part 1: voice notes (`app/services/voice.py`)

- **Input.** An inbound audio message goes through the existing Graph media download (`messaging.client_for(account).download_media`). The audio stays in memory and is **never stored**. The existing media handling is unchanged.
- **Limits.** Maximum **2 minutes** (120 s) and **16 MB**. Ogg/Opus length is read from the last page's granule position before transcription. A longer or larger note gets a polite text reply and is not transcribed.
- **Speech-to-text provider.** Uses the existing AI provider layer. A workspace's own key comes first (OpenAI or Groq, through `ai_agent.connection`). Otherwise the platform key is used. OpenAI-compatible endpoint `/v1/audio/transcriptions`, `verbose_json`. Without any key the note is not transcribed.
- **Languages.** Hindi, English, Hinglish, and auto-detect. Hinglish has no separate label: it is recorded as `hi` or `en` by the provider's detected language. The optional `voice.language` hint steers the provider.
- **Output.** `messages.transcript` and `messages.transcript_lang` are set. The agent replies to the transcript as text, with the same guardrails, handoff, and AI pause on owner reply as typed text.
- **Quota.** `voice_minutes_per_month` (pro 300, premium 1000, others 0) is checked with the `quotas.enforce` semantics. Over quota: no transcription, the owner is notified, and the agent asks the customer to type. Owner notification uses the outbound webhook (`voice_quota_exceeded`) plus the `voice-limit` label, because the product has no in-app notification channel for this.
- **Inbox.** The transcript appears under the voice note with its language (`app/api/inbox.py`, `frontend/src/app/dashboard/inbox/page.tsx`).

Env vars (optional, for the platform STT key): `STT_PLATFORM_PROVIDER` (default `openai`), `STT_PLATFORM_API_KEY`, `STT_OPENAI_MODEL` (default `whisper-1`), `STT_GROQ_MODEL` (default `whisper-large-v3-turbo`).

Privacy policy draft text (docs only; not published): *"Voice notes that customers send to your WhatsApp number may be sent to a speech-to-text provider (OpenAI or Groq, depending on your settings) to create a text transcript. The audio is not kept by TalkForGrow after transcription. The provider is a sub-processor under our data processing terms."* Confirm with counsel before publishing.

---

## 4. Part 2: review engine (`app/services/review_engine.py`, `revenue_autopilot/plays.py`)

- **Play.** `review_request` is a play in the 3A framework: standing authorization, first-batch review, caps, quiet hours 10:00–20:00 local, and the 72-hour global per-contact cap. Gated by `review_engine`.
- **Trigger.** A payment link paid, or a deal won, `after_hours` ago (default 24). Only events in the last 30 days.
- **Frequency.** At most **1 request per contact per 90 days** (send history is read over the 90-day window; the 3A 31-day window was too short and was widened).
- **Message.** One approved MARKETING template asks **every** eligible customer for a Google review with the owner's validated link. The template must also include "Tell us privately". **There is no review gating**: every customer gets the link regardless of earlier replies. A test asserts this.
- **Link validation.** https only, Google hosts only (g.page, google.com, maps and business subdomains, goo.gl short links), at most 500 characters.
- **Private feedback.** A reply containing "tell us privately" is flagged `private_feedback`, the conversation is labelled `private-feedback` and `needs-human`, its inbox status becomes `intervened`, a human is assigned, and an outbound webhook is emitted. **No automatic reply and no AI reply.**
- **Results card.** "Reviews" on the AI actions page, shown only with `review_engine`: link, template, play status, approve or pause, the first-batch review, and stats. Requests sent (30 days) and private feedback (90 days) are counted. **Link clicks are not tracked** (WhatsApp template links have no click tracking here), so the card shows a note instead of a number.
- **Revenue page.** Unchanged (four plays). The review play has its own card on AI actions.

---

## 5. Part 3: AI coach (`app/services/ai_coach.py`, `app/api/ai_coach.py`)

- **Schedule.** Scheduler job `ai_coach` runs per tenant. It acts only on **Monday at or after 09:00 local**, once per week per tenant, and only for plans with `ai_coach`.
- **Data.** The last 7 days of AI handoffs, low-confidence replies, and "don't know" replies (regex in `ai_coach.py`), each with the customer question before it.
- **Masking.** Phone numbers and customer names are masked (`onboarding.inputs` masking) **before any model call**. A test asserts that the number, email and names do not reach the model, and that `[number]` and `[email]` do.
- **Cap.** At most **2 AI calls per tenant per week**. Only calls actually made are counted. A second run in the same week returns 409 and makes no call.
- **Report.** Top unanswered themes with counts, draft FAQ suggestions, slow-reply stats (median first reply, chats unanswered over 2 h), and AI vs human share of business replies.
- **Fallback.** With no AI available, themes are grouped without AI and draft answers carry the placeholder `[write your answer here]`.
- **Accept.** Owner can Accept (which runs `add_knowledge_text` through the tools executor, so the knowledge-source quota applies; a full quota gives 409), Edit (title and answer before accepting), or Dismiss. **Nothing is added without acceptance.**
- **Page.** `/dashboard/ai-coach`, behind `UpgradeGate` (`ai_coach`). The approved owner briefing template is not changed.

---

## 6. Tests

New test files (all pass): `tests/test_phase3b_voice.py` (17), `tests/test_phase3b_reviews.py` (15), `tests/test_phase3b_coach.py` (14). Plan snapshot and keys in `tests/test_plan_gating.py` (18 pass). Part 0 tests in `tests/test_phase3a.py`.

Full backend suite on `wa_test`:

| Run | Result |
|---|---|
| 1 | **450 passed** in 210 s |
| 2 | **450 passed** (exit 0) |
| 3 | **Failed: 2 failed, 448 passed** (237 s). `tests/test_phase0_1.py::test_followup_ai_step_sends_its_backup_text_on_free` and `::test_followup_ai_step_runs_on_starter`: `asyncpg.exceptions.InvalidColumnReferenceError: there is no unique or exclusion constraint matching the ON CONFLICT specification` on the INSERT into `followup_enrollments`. The partial unique index `uq_followup_active_enrollment` was absent from `wa_test` during that run. It is present now. Cause not determined: no migration or test in the repo drops it. |
| 4 | **450 passed** (218 s) |
| 5 | **450 passed** (211 s) |
| 6 | **450 passed** (220 s) |

The spec's "green three times" is met by consecutive runs 4, 5 and 6. Run 3 is reported as it happened, and its cause is open (see section 9, item 11).

Coverage of the spec's test list: starter and growth 402, pro and premium 200 on the new routes, plan snapshot unchanged except the new keys; voice cases (happy path, quota counting, language hint, over 2 minutes, over 16 MB, provider duration over the limit, over quota, quota 0, BYOK vs platform key, no key, provider failure, inbox transcript, audio not stored); review cases (trigger rules, caps, 90-day repeat blocked, no gating, private feedback handled by a human, gating checks); coach cases (masking before the model call, 2-call cap, suggestions not applied before acceptance, accept through the executor and quota, weekly job once per week, fallback without a key).

Checks: `npx tsc --noEmit` **passes** (no output, exit 0). ESLint on the changed and new files **passes** (exit 0) after escaping apostrophes in JSX text.

---

## 7. Browser QA (fresh `wa_qa`, mocks only)

Setup: `wa-qa-db` (postgres:16-alpine, port 55433) created fresh. `alembic upgrade head` (to 0016), `scripts/seed_plans.py`, `scripts/seed_qa.py`, `scripts/seed_phase3a_qa.py`. Backend on :8000, fake Meta and AI server on 127.0.0.1:8099 (`qa/fake_meta.py`, extended with voice media, a mock speech-to-text endpoint, and an unsure-answer reply). Frontend on :3000 (the existing dev server). No real Meta, WhatsApp, speech or AI provider was called.

Scripts: `qa/phase3b_voice.py` (posts a signed voice or text webhook to the premium workspace), `qa/phase3b.mjs` (Playwright). The password is read only from `QA_PASSWORD`.

Results (`docs/qa/phase3b/results.json`, **9 of 9 pass**):

| Area | Check | Result |
|---|---|---|
| Voice | Inbox shows the transcript under the voice note | PASS (screenshot `01_inbox_voice_transcript.png`) |
| Voice | AI replies to the transcript as text | PASS |
| Reviews | Reviews card on AI actions for premium | PASS (`02_reviews_card.png`) |
| Reviews | Owner saves a valid Google review link (validated on the server) | PASS |
| Coach | Report shows with a draft FAQ | PASS (`03_ai_coach_report.png`) |
| Coach | Accepting a draft adds one knowledge source via the executor (1 → 2) | PASS (`04_ai_coach_after_accept.png`) |
| Gates | Starter sees the upgrade screen | PASS (`05_gate_starter_ai_coach.png`) |
| Gates | Growth sees the upgrade screen | PASS (`05_gate_growth_ai_coach.png`) |
| Gates | Pro can open the coach (200) | PASS (`05_gate_pro_ai_coach.png`) |

Also checked by signed webhook (no screenshot): a text reply "Tell us privately: …" is stored as private feedback, the conversation is `intervened` with labels `private-feedback` and `needs-human`, and **no automatic reply** is sent.

Migration round trip on `wa_qa`: `alembic downgrade 0015` then `upgrade head` both succeed; `alembic current` and `heads` both show **0016 (head)**.

QA not covered in the browser (covered by backend tests instead): the review request being sent by the scheduler after approval and the first-batch review step; the voice over-quota owner notice; the FAQ edit-then-accept path in the browser.

Teardown: `wa-qa-db` container removed; the fake Meta server and the backend started for this QA were stopped by PID. The Phase 2D dev server (port 3000, PID 31184), Docker's `wslrelay` (PID 13768), and `wa-test-pg` were left running.

---

## 8. Existing tests changed

These are the only changes to existing tests. Each is explained:

1. **`tests/test_phase3a.py`, migration head pin.** The 3A test asserted head `0015`. With migration 0016 the head is 0016, so the test was renamed `test_migration_0016_is_the_single_head` and now asserts head `0016` with down_revision `0015`. This is a necessary consequence of adding the migration, not a change of behaviour.
2. **`tests/test_plan_gating.py`, plan snapshot.** The snapshot test now excludes `voice_minutes_per_month` (the new quota key), and the three new feature keys are checked explicitly. The spec authorizes this ("snapshot tests updated to allow only these new keys").
3. **`tests/conftest.py`, `FakeMeta` lookaside.** The media lookaside serves stored bytes when a media id has them, and falls back to the old PNG otherwise. This is additive test infrastructure; existing tests get the same bytes as before.

Part 0 added new tests to `tests/test_phase3a.py` and changed none of the existing ones beyond item 1.

---

## 9. Deviations and open questions

1. **Scale and enterprise plans.** The three new keys are explicitly off and voice quota is 0, per the spec's literal wording. Confirm whether these plans should also get voice.
2. **Second follow-up is almost always the template** (see 0.1). The 72-hour gap makes the AI second message unreachable in practice. Confirm whether the rule should change.
3. **Link clicks are not tracked.** Clicks are shown as "not tracked" rather than a number. Adding tracking needs a redirect domain, which is a product decision.
4. **Hinglish** is not a separate language label; it is recorded as `hi` or `en` from the provider's detected language.
5. **Non-Ogg audio** cannot be length-checked before transcription, so the provider's duration is checked after the call, and the transcription cost is incurred.
6. **Owner notice for voice quota** uses the outbound webhook and a label, because the product has no in-app notification channel for this.
7. **Privacy policy text** is a draft in section 3 and has not been published. It needs counsel review.
8. **Private feedback** puts the conversation under human ownership (`intervened`) and sends no automatic reply, as specified. Confirm the owner is expected to answer these in the inbox.
11. **Run 3 failure.** One of the three runs failed on the follow-up unique index (see section 6). Three consecutive runs after it passed. The cause is not identified. If it recurs, check whether the `wa_test` schema changed during the run.
9. **Cosmetic:** `api/ai_coach.py` uses `ai_coach.timezone.utc`, which works but should import `timezone` directly. Left as is in this phase.
10. **Browser QA scope:** see section 7 for the paths covered by backend tests only.
