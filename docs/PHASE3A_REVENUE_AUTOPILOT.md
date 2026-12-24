# Phase 3A: revenue autopilot (not deployed)

Branch: `feature/pro-phase3a`, created from `feature/pro-phase2e` (`1648f56`).
Migration: **0015** `0015_revenue_autopilot` (down_revision `0014`). Single head: **0015**.
Gate: the feature key `revenue_autopilot` only. Internal plan `premium`, shown as **Premium Plus**. No plan id or name is checked in code.
Status: committed locally only. Not pushed, deployed or merged. Nothing was billed.

## 1. What it does

The autopilot finds money the business is leaving on the table, proposes four plays, and runs them only inside a standing authorization the owner approved. Every play shows its ₹ figure, and every send is checked again at send time.

| Play | Who it targets | Template category | Frequency limit | ₹ estimate |
|------|----------------|-------------------|-----------------|------------|
| `payment_recovery` | Unpaid payment links created more than 24 hours ago, for customers who can receive messages | UTILITY | At most 2 reminders per link, at least 48 hours apart | Exact: sum of the unpaid link amounts |
| `lead_followup` | (a) a conversation where the business replied, then the customer was silent for 24 hours; or (b) an open early-stage deal (probability 50 or less) idle for 3 days | MARKETING | At most 2 per contact per 14 days | Sum of open deal values (only when deals exist) |
| `win_back` | A customer with a paid link or order, and no message from them in the last 60 days | MARKETING | At most 1 per contact per 30 days | Estimate: eligible count × median paid link over 180 days (labelled) |
| `renewal_reminder` | A renewal date in the owner's chosen contact field (for example `membership_expiry`), or last paid date + cycle days, within the next 3 days | UTILITY | At most 1 per contact per cycle | Last paid amounts (labelled), only when a paid link exists |

Message source rules:

- Inside the customer's 24-hour window, `lead_followup` may use an AI-written follow-up. The AI path reuses the agent's guardrails. Its message text is written at send time.
- Outside the window, every play sends an approved template of the play's category. A MARKETING template is never used for a UTILITY play, and the reverse is also refused.
- Free text is never sent outside the 24-hour window.

## 2. Opportunity scan

- One scheduler job per workspace, `revenue_autopilot`, in `app/services/scheduler.py`. It scans at most every 6 hours.
- Each scan writes an `autopilot_snapshots` row (`data` JSON with per-play eligible counts, skipped counts by reason, ₹ estimate, and `estimate_kind`) and stores `last_scan_at` in the workspace's `revenue_autopilot` settings.
- The header shows "₹X on the table" from the latest snapshot, with a per-play breakdown on each card. If there is no snapshot, or it is older than 6 hours, the overview scans first.

## 3. Standing authorization and the first-batch review

**Approve play** (owner or admin only):

1. Checks the play has an approved template of the play's category. A missing template returns `400 template_missing`. Any other failure returns `400` with a reason.
2. Writes an authorization on the play: `approved_by`, `approved_at`, `rules_snapshot` (template id and version fingerprint, daily cap, monthly budget, quiet hours, contact gap, and the audience rules), and `status = active`.
3. Creates **one pending first-batch review** through the executor. It shows up to 5 of the first messages, first names only, no phone numbers. **Nothing is sent at approval.**

**First batch:**

- Approving the review sets `first_batch_status = approved`. The next scheduled run may then send within the rules. Rejecting it sets `first_batch_status = rejected` and pauses the play.
- A pending first batch blocks automatic sends for that play.

**Invalidation.** `rules_hash` is a SHA-256 over the play key, the template fingerprint, the settings (without `last_run_at`), the daily cap, the monthly budget, the quiet hours and the contact gap. If any of them changes, `status` becomes `needs_reapproval` and nothing sends until the owner approves again. Pause and resume with an unchanged hash keeps the existing authorization.

**Automatic runs.** `run_play` is a costly tool. The executor's new `auto_check` hook (see section 10) lets it run without a per-send approval only when all of these hold: the authorization is `active`, the first batch is approved, and the rules hash matches. Otherwise it creates a normal pending approval.

**Owner controls:** Pause play, Revoke (stops the play; the owner must approve it again before it can run), Pause all (one switch that stops every play in the workspace). Pause all is checked before every send.

**Status labels shown on each card:** Not approved, Waiting for first-batch review, Active, Paused, Needs re-approval, Revoked, and `Blocked: <reason>` (the reason is in plain words, for example "template not approved").

## 4. Caps, budget, quiet hours and the 72-hour rule

Defaults (tenant-editable, each with a server-side maximum):

| Setting | Default | Maximum |
|---------|---------|---------|
| Daily cap, payment_recovery | 50 | 1,000 |
| Daily cap, renewal_reminder | 50 | 1,000 |
| Daily cap, lead_followup | 25 | 1,000 |
| Daily cap, win_back | 25 | 1,000 |
| Monthly budget across all plays | ₹1,000 (`100000` paise, estimate) | ₹100,000 |
| Quiet hours | 10:00 to 20:00, business timezone | whole hours, start before end, 0 to 24 |
| Gap between autopilot messages to one customer | 72 hours | 720 hours |

- **Quiet hours.** A send happens only when the current hour in the business timezone is from `start` up to `end`. Outside those hours the batch skips with `quiet_hours`.
- **Budget.** Each send is charged an estimate from `COST_PAISE` (marketing ₹0.80, utility ₹0.15, in-window AI 0). These are labelled estimates, not Meta's actual charges.
- **Daily cap and budget** are checked before each send, and the skip is counted, not written as a row.
- **Quality.** The account's worst connected WhatsApp quality rating drives the following. RED pauses all autopilot, sets `paused_reason = quality_red`, and emits an outbound webhook `autopilot_paused`. YELLOW halves every daily cap for that day. If no account is connected, the rating is UNKNOWN and nothing changes.
- **72-hour rule.** No customer receives two autopilot messages within 72 hours, across plays. The check is against the `autopilot_sends` history.

## 5. Compliance

Every customer-facing send goes through the Phase 2A tools executor (`run_play`), the Phase 2B send-eligibility rules, and `messaging.send_message`. The rules in code:

- **Opt-in and opt-out.** `send_eligibility.autopilot_block_reason` always requires `whatsapp_opt_in = true` and `opted_out = false`, and no setting can disable that. Reasons: `no_contact`, `opted_out`, `no_opt_in`.
- **STOP.** When a customer sends STOP, the inbound handler opts them out and calls `cancel_queued_for_contact`. Queued autopilot rows for that customer are cancelled before they send. The customer's contact record is re-read just before each queued row sends, so a STOP that arrives in between still blocks the send.
- **Window.** Free text only inside the 24-hour window. Otherwise a template, and that template must be APPROVED and of the play's category.
- **Missing template.** When a play has no template, the page offers "Draft a template". That runs the template autopilot's `draft_template` tool. It creates a draft only. Nothing is submitted to Meta.
- **AI.** The in-window AI follow-up reuses the agent's guardrails. If the AI is not set up, or hands the chat to a human, the send is skipped with `ai_unavailable` or `ai_handoff`.

## 6. Attribution and ROI

- **Method.** The attribution step runs on each scheduled tick and is idempotent. It recomputes over the last 31 days, so running it twice changes nothing.
- **Payment recovery.** A payment link that is paid within 7 days after an autopilot reminder for that link is attributed to that send. `recovered_amount` is the link amount.
- **Other plays.** A paid link or order from the customer, within 14 days after the latest earlier autopilot send to that customer, is attributed to that send.
- **Replied.** A send is marked `replied` when the customer's `last_inbound_at` is after the send. This is an approximation (it does not match message text).
- **Outcomes.** `paid`, `replied`, `read`, `delivered`, `failed` or `sent`, from the send and the message status.
- **Payment links.** Autopilot does **not** create payment links, and it does **not** change `payment_links.source`. Attribution is recorded on `autopilot_sends` (`ref_id` holds the link id as text). This is a deviation from the spec (see section 11).
- **ROI.** `GET /api/analytics/roi` adds an `autopilot` section only for workspaces with the feature (`recovered_paise`, `sends`, and a row per play with sends, replies, paid and recovered). The ROI page shows "Recovered by autopilot" only in that case.
- **Billing.** Nothing is billed. Outcome billing stays "Coming soon".

## 7. Data model

Migration `0015_revenue_autopilot` (additive, new tables only; head 0015):

- `autopilot_plays`: `tenant_id`, `play_key`, `enabled`, `settings` (JSON), `template_id` (FK `whatsapp_templates`, on delete set null), `status` (`none`, `active`, `paused`, `revoked`, `needs_reapproval`), `approved_by`, `approved_at`, `rules_snapshot` (JSON), `first_batch_status` (`none`, `pending`, `approved`, `rejected`), `revoked_at`. Unique `(tenant_id, play_key)`.
- `autopilot_sends`: `tenant_id`, `play_key`, `contact_id`, `ref_type`, `ref_id` (text), `authorization_id` (FK `autopilot_plays`), `message_id` (FK `messages`), `template_id`, `in_window`, `cost_estimate` (paise), `sent_at`, `outcome` (default `sent`), `recovered_amount` (paise), `skipped_reason`, `detail`. Indexes `ix_autopilot_sends_tenant_contact_sent` on `(tenant_id, contact_id, sent_at)` and `ix_autopilot_sends_tenant_play_sent` on `(tenant_id, play_key, sent_at)`.
- `autopilot_snapshots`: `tenant_id`, `computed_at`, `data` (JSON).

No new environment variable. Workspace settings live in the existing workspace settings JSON under the key `revenue_autopilot`.

Downgrade drops the three tables. See `docs/RELEASE_PLAN.md` section 5: this loses autopilot history.

## 8. API

All routes are under `/api/revenue-autopilot`, require the `revenue_autopilot` feature (a workspace without it gets `402`), and most require owner or admin.

| Method and path | What it does |
|-----------------|--------------|
| `GET /overview` | Header figures, plays with status labels and results, settings, activity, approved templates. Scans if the snapshot is missing or older than 6 hours. |
| `GET /plays/{key}/preview` | Audience count, up to 5 first messages (first names only), skip counts by reason. |
| `PUT /plays/{key}` | Enable or disable, choose a template (category checked), change settings. Any change marks the play `needs_reapproval` when it affects the rules. |
| `POST /plays/{key}/approve` | Creates the authorization and the first-batch review. |
| `POST /plays/{key}/pause` and `/revoke` | Pause or revoke one play. |
| `POST /plays/{key}/draft-template` | Creates a draft template through the template autopilot. |
| `POST /pause-all` | `{paused, reason}`. |
| `PUT /settings` | Daily caps, monthly budget, quiet hours, contact gap. A change that affects a play's rules marks that play for re-approval. |
| `POST /reviews/{approval_id}/approve` and `/reject` | Decide the first-batch review. Reject pauses the play. |

## 9. Frontend

- `frontend/src/app/dashboard/revenue-autopilot/page.tsx`: the page. Wrapped by the existing gate (`UpgradeGate` for `revenue_autopilot`, added to `ROUTE_FEATURES` in `components/dashboard/UpgradeGate.tsx`). Nav item in `components/dashboard/navConfig.ts`. Manager-only in the UI, with a plain message for others.
- `frontend/src/lib/api.ts`: types and the `revenueAutopilot` client. `RoiReport.autopilot` is optional.
- `frontend/src/app/dashboard/roi/page.tsx`: "Recovered by autopilot" block, shown only when the report has the `autopilot` section.
- `frontend/src/lib/site/plans.ts`: `COMING_SOON` now holds only `outcome_billing`. `frontend/src/components/site/PricingTable.tsx` shows "Revenue autopilot" as a normal item on Premium Plus.

## 10. Executor change (shared code)

`app/services/tools/core.py`:

- `ToolSpec` gained two optional fields, both defaulting to the old behaviour: `auto_check` (a function that decides whether a costly tool may run without per-call approval; any exception counts as "no") and `commits_inside` (see below).
- `execute()` runs a costly tool directly only when `auto_check` returns true. Tools without `auto_check` behave exactly as before.
- `commits_inside`: the handler runs without the savepoint, and on failure the session is rolled back instead. The reason: `messaging.send_message` commits, and a commit inside a savepoint closes it. Only `run_play` sets this flag.
- `approve()` now reads `row.id` and `row.args` before the commit. Before this fix, approving a review whose handler had committed raised `MissingGreenlet` (found in browser QA; see section 12).

## 11. Deviations and design notes

1. **No new payment links.** The spec says payment links created or reminded by autopilot get `source="autopilot"`. Autopilot reminds about existing unpaid links and does not create links, so `payment_links.source` is not changed. Attribution is kept on `autopilot_sends` instead. (This is the decision the spec left open: "additive column or metadata; document".)
2. **First-batch rejection while paused.** A first-batch approval refused because pause-all is on is marked failed by the executor. The scheduler recreates the review on its next tick, and the owner approves it again after resuming. This is the executor's generic behaviour for a refused approval, applied here.
3. **AI text is written at send time.** The first-batch review shows the placeholder "A short follow-up written by your AI agent" for AI items, because the text does not exist until the send.
4. **In-window AI is rare by default.** `lead_followup` only reaches the 24-hour window when the quiet period is set shorter than 24 hours. With the default 24-hour quiet period, every lead follow-up uses an approved MARKETING template.
5. **Replies are approximate.** See section 6.
6. **Deal "idle" uses `Deal.updated_at`.** There is no separate last-activity field.
7. **Renewal cycle path** uses the contact's paid link history, not an orders table.
8. **Budget is an estimate.** Per-message costs are constants, labelled "estimate" on the page. They are not Meta's billed amounts.
9. **RED alert** is an outbound webhook event (`autopilot_paused`) plus the banner on the page. There is no email or WhatsApp alert to the owner.
10. **Generic reject does not pause.** Rejecting a review through the general `/ai-actions` reject does not pause the play. The revenue route's reject does.
11. **Test infrastructure.** `tests/conftest.py` freezes the clock in `app.services.revenue_autopilot.engine` and `.plays`, like the other modules.
12. **Executor change.** Section 10 adds two optional fields to `ToolSpec`. Existing tools do not set them.

## 12. Bugs found and fixed during this phase

- **`messaging.send_message` commits, which closed the executor's savepoint.** Found by the first test run (7 failures). Fixed with the `commits_inside` flag.
- **Approving a review after a send raised `MissingGreenlet`.** Found by browser QA (the approval endpoint returned a 500, which the browser reported as a CORS error). Fixed in `core.approve`. A regression test covers a refused approval while paused: `test_review_approved_while_paused_is_refused_cleanly_then_recreated`. It was not run against the unfixed code, so it has not been shown to fail without the fix. The QA traceback is the evidence.
- **Revenue autopilot disappeared from the pricing page.** Removing it from `COMING_SOON` removed the row entirely. Fixed by listing it as a normal item.
- **A send-path test used a wrong import path** (`app.services.messaging`). Fixed to `app.services.whatsapp.messaging`.
- **Two test expectations were wrong**, not the engine: an opted-out contact is excluded by the audience (correct), and the reminder spacing test needed the 72-hour gap as well as the 48-hour spacing.

## 13. How to test

Automated tests run only on the test database (`wa-test-pg`, `localhost:55432`, database `wa_test`).

```powershell
cd backend
$env:TEST_DATABASE_URL = "postgresql://postgres:postgres@localhost:55432/wa_test"
$env:PYTHONIOENCODING = "utf-8"
.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests/test_phase3a.py
```

The full suite (conftest drops the schema and runs `alembic upgrade head` each session, so migration 0015 is applied every time):

```powershell
.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests
```

Browser QA ran on a separate QA database only (`wa_qa`, `localhost:55433`, container `wa-qa-db`). Scripts: `qa/phase3a.mjs` and `backend/scripts/seed_phase3a_qa.py` (QA database only, refuses any other URL). The QA owner password is read from the environment variable `QA_PASSWORD` and is not written to any file.

## 14. Test results

**Automated, `wa_test` only (`wa-test-pg`):**

- `tests/test_phase3a.py`: 36 tests. Covers gating (402 for starter, growth and pro; 200 for premium), audiences (payment, lead and deal, win-back, renewal by custom field and by cycle), tenant isolation, opt-in and opt-out, standing authorization (approval creates one review of up to 5, no sends at approval, approved review lets the next run send within caps), rejected first batch pauses, `run_play` without authorization creates a pending approval, paused and revoked plays never send, caps and template changes require re-approval, template checks (approved, category, missing), daily cap, monthly budget, quiet hours (`engine.run_batch` with an explicit time), 72-hour gap across plays, reminder limit and spacing, RED pauses all, YELLOW halves caps, pause-all switch, STOP cancels queued sends (through the real webhook path), AI in-window versus template outside the window, attribution within 7 days and not after, ROI autopilot section only for premium, scan totals, scan at most every 6 hours, scheduler stats key, migration single head 0015, and the refused-while-paused approval.
- **Full backend suite, three consecutive runs: 395 passed, 0 failed, 0 SAWarning each time** (359 existing tests plus 36 new). Logs: `p3a_full_run1.log`, `p3a_full_run2.log` and `p3a_full_run3.log` in the session scratchpad. Each run took about 3 minutes.
- `alembic heads` on `wa_qa` after the rebuild: `0015 (head)`.

**Frontend:**

- `npx tsc --noEmit`: exit 0.
- `npx eslint` on the changed frontend files (`revenue-autopilot/page.tsx`, `roi/page.tsx`, `lib/api.ts`, `navConfig.ts`, `UpgradeGate.tsx`, `lib/site/plans.ts`, `components/site/PricingTable.tsx`): exit 0.

**Browser QA, `wa_qa` only (freshly rebuilt from scratch for the final run):**

Final run: **33 of 33 checks passed** (`docs/qa/phase3a/phase3a-results.json`).

| Area | Result |
|------|--------|
| Overview: "On the table", "Recovered this month", four play cards, pause-all switch | Pass |
| Approve payment recovery: "Waiting for first-batch review", first messages with first names, nothing sent at approval | Pass |
| First-batch approval: scheduler sends 2 reminders within the rules, each logged with its authorization and template, sent within 10:00 to 20:00 local time, stored with sender_type `autopilot` | Pass |
| Mocked payment: one reminded link marked paid, attributed with the exact amount (₹9); overview and page show the same recovered figure | Pass |
| Lead follow-up: one quiet lead sent, outside the 24-hour window as an approved template; no customer got two autopilot messages within 72 hours | Pass |
| Pause all: switch shows Paused, renewal play sends nothing while paused; resume: first-batch review recreated, approved, one renewal reminder sent | Pass |
| Renewal reminder only for the customer inside the 3-day window | Pass |
| ROI page for premium: "Recovered by autopilot" | Pass |
| Pricing: revenue autopilot listed on Premium Plus without "Coming soon"; outcome billing still "Coming soon" | Pass |
| Pro workspace: upgrade prompt, no `/revenue-autopilot/` call, no controls, no ROI autopilot block | Pass |
| Premium: no 402, no 5xx, no unexpected console errors (one expected 409 from the refused paused approval) | Pass |

**Earlier QA runs** (same rebuild procedure) found the bugs in section 12. The first run was 27 of 31; the second was 32 of 33, with the 500 and the pricing gap still open. The approve regression was found in the second run; the fix and the final rebuild gave 33 of 33.

**Screenshots** in `docs/qa/phase3a/`:

- `01-overview.png`: header, play cards, pause-all switch
- `02-first-batch-review.png`: payment recovery review with first messages
- `03-payment-recovery-sent.png`: card after the sends (Active)
- `04-recovered.png`: recovered figure after the mocked payment
- `05-lead-followup.png`: lead follow-up card
- `06-paused-all.png`: pause-all on
- `07-roi-recovered-by-autopilot.png`: ROI block for premium
- `08-pricing.png`: Premium Plus pricing item
- `09-pro-gate.png`: pro workspace upgrade prompt

**Known QA data artifact:** the QA seed names customers "QA Customer N", so the first names in the messages read "QA". This comes from the seed data, not the product.

**QA environment teardown:** the `wa-qa-db` container was removed. The QA backend (port 8000) and the fake Meta server (port 8099) were started in this phase and stopped by PID. The frontend dev server on port 3000 (PID 31184) was started in Phase 2D and was not stopped; QA used it, and it serves the working tree.

## 15. Open questions

1. Should a first-batch review refused while paused be kept as pending instead of marked failed? (The current behaviour follows the executor's general rule.)
2. Should the budget use Meta's actual per-message prices (by country and category) instead of the constants? That needs a pricing source.
3. Should the default quiet period be shorter than 24 hours, to make in-window AI follow-ups reachable by default?
4. Should the RED alert also reach the owner by email or WhatsApp, not only the webhook and banner?
5. Should autopilot ever create payment links, so that `payment_links.source = "autopilot"` can be used directly? That changes the payment flow and is out of scope for 3A.
