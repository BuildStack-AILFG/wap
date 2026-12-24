# Release plan: Phase 0 to 3B (not deployed)

Status: documents only. Nothing here has been deployed. This plan is for the release owner to follow when they choose to release.
Branch: `feature/pro-phase3a` (built on `feature/pro-phase2e`, `feature/pro-phase2d`, `feature/pro-phase2c` and earlier). Nothing is pushed or merged.
Migration head at release: **0016** (`0016_phase3b_voice_review_coach`, down_revision `0015`). Phase 3A added migration 0015 (see `docs/PHASE3A_REVENUE_AUTOPILOT.md`). Phase 3B adds migration 0016; see `docs/PHASE3B.md`.

## 1. Deploy order

Follow this order exactly. Each step has a stop condition. Do not go to the next step until the current one is verified.

1. **Freeze and back up the production database.**
   - Pause new template submissions and onboarding go-lives for the release window (announce it to owners in-app if you can).
   - Take a logical backup and keep it outside the database host:
     ```powershell
     pg_dump --format=custom --no-owner --file "release-backup-$(Get-Date -Format yyyyMMdd-HHmm).dump" "$env:PROD_DATABASE_URL_SYNC"
     ```
   - Verify the backup opens: `pg_restore --list <file> | Select-Object -First 5`. **Stop** if the file is empty or the list fails.
2. **Rehearse on a staging copy** (section 3). **Stop** if any check in section 3 fails.
3. **Run the migration on production:**
   ```powershell
   cd backend
   $env:DATABASE_URL_SYNC = "<production sync URL>"   # set only in this shell; never commit it
   .venv\Scripts\python.exe -m alembic current          # expect 0014
   .venv\Scripts\python.exe -m alembic upgrade head     # to 0015
   .venv\Scripts\python.exe -m alembic current          # expect 0015 (head)
   ```
   Check: `SELECT id, quotas::jsonb ->> 'max_templates' FROM plans ORDER BY id;` must return 10, 10, 10, 25, 50, 100, 999999 and 999999 for free, trial, starter, growth, pro, premium, scale and enterprise. **Stop** if any row is missing its value.
   Check: `\dt autopilot_*` lists `autopilot_plays`, `autopilot_sends` and `autopilot_snapshots`, all empty on the first day. **Stop** if any is missing.
4. **Deploy the backend** (the same build that was tested on `wa_test`). Start it. Check `GET /api/health` returns OK (it checks database reachability), and that the scheduler log shows a tick.
5. **Deploy the frontend** (the Next.js build from the same commit). Check the public pricing page and the dashboard load.
6. **Set the environment variables** (section 2) before step 4 if they are read at start-up.
7. **Run the smoke-test checklist** (section 4) on production with a test workspace you own. **Roll back** if any item fails that affects a paying plan.
8. **Announce** the Growth to Pro rename to owners (section 6), once the smoke tests pass.

## 2. Environment variables and settings

Add these before the backend starts. Existing variables are unchanged. Phase 3A adds **no** environment variable.

| Variable | Needed for | Required? | Notes |
|----------|------------|-----------|-------|
| `PLATFORM_WA_PHONE_NUMBER_ID` | Sending the owner briefing and platform messages from TalkForGrow's own WhatsApp number | Yes, for the briefing | Empty means no platform sends. |
| `PLATFORM_WA_ACCESS_TOKEN` | Same | Yes, for the briefing | A system-user token. Keep it in the secret store. |
| `PLATFORM_BRIEFING_TEMPLATE_NAME` | Name of the approved briefing template (default `daily_business_summary`) | Optional | Must match the template approved in Meta. |
| `PLATFORM_BRIEFING_TEMPLATE_LANGUAGE` | Language of that template (default `en`) | Optional | |
| `PLATFORM_BRIEFING_TEMPLATE_APPROVED` | Set to `true` only after Meta approves the briefing template | Yes, for the briefing | Default `false`: the briefing does not send until this is `true`. |
| `AI_GATEWAY_API_KEY` or `ANTHROPIC_API_KEY` | Onboarding AI drafts, template autopilot and the AI agent | Yes, for AI features | The gateway key is used when set, otherwise the Anthropic key. Without either, AI calls are refused and owners see the FAQ retry item. |
| `META_APP_ID`, `META_APP_SECRET`, `META_CONFIG_ID` | Embedded Signup and the webhook signature check | Yes (existing) | Unchanged in this phase. |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | Payment links and plan checkout | Yes (existing) | Unchanged in this release. Confirm the mode (test or live) before release. |
| `ENCRYPTION_KEY` | Encrypting stored secrets | Yes (existing) | Changing it makes stored secrets unreadable. Do not change it in this release. |
| `STT_PLATFORM_PROVIDER` | Speech-to-text provider for voice notes when a workspace has no own key (`openai` or `groq`, default `openai`) | Optional (Phase 3B) | Without a key, voice notes are not transcribed and the customer is asked to type. Recorded as a sub-processor. |
| `STT_PLATFORM_API_KEY` | Key for that provider (the platform fallback) | Optional (Phase 3B) | Keep it in the secret store. Empty means no platform transcription. |
| `STT_OPENAI_MODEL`, `STT_GROQ_MODEL` | Transcription models (defaults `whisper-1`, `whisper-large-v3-turbo`) | Optional (Phase 3B) | |

**Platform setting (in the database, not an environment variable):**

- `onboarding_ai_calls_per_run`: the AI call cap per onboarding run. Default **6**, clamped to 0 to 50. It is read from `platform_settings` each time. No change is needed at release. Set it only if you want a different cap.

No new environment variable is added by the migration. Migration 0014 only changes the plan quota JSON. Migration 0015 only adds three new tables. Migration 0016 adds two nullable message columns (`transcript`, `transcript_lang`), two coach tables, and the three new feature keys and the voice quota in the plan JSON.

**Phase 3A settings (no release action needed; they are per workspace and owner-editable):**

- Per-workspace `revenue_autopilot` settings, stored in the workspace's settings JSON. They exist only for workspaces that have the `revenue_autopilot` feature (internal plan `premium`, shown as Premium Plus). Defaults: daily caps payment_recovery 50, renewal_reminder 50, lead_followup 25, win_back 25; monthly budget ₹1,000 (`100000` paise, an estimate); quiet hours 10:00 to 20:00 in the business timezone; 72 hours between autopilot messages to one customer. Each has a server-side maximum (daily cap 1,000; monthly budget ₹100,000).
- Scheduler job `revenue_autopilot` (in `app/services/scheduler.py`). It runs with the other jobs, so `SCHEDULER_ENABLED=false` stops it. It scans each workspace at most every 6 hours and runs the approved plays at most every 10 minutes.
- Cost estimates are constants in code (`app/services/revenue_autopilot/plays.py`, `COST_PAISE`): marketing ₹0.80, utility ₹0.15, in-window AI 0. They are labelled as estimates on the page. Changing them needs a code change and a release.

**Phase 3B settings (no release action needed; per workspace, owner-editable, stored in the workspace settings JSON):**

- `review_engine.google_review_url`: the owner's Google review link, validated (https, Google hosts only). The review play stays off until it is set and the template is approved.
- `voice.language`: optional speech language hint (`hi` or `en`). Default: auto-detect.
- `voice_usage`: seconds of voice notes transcribed this month, keyed `YYYY-MM`. Used against the `voice_minutes_per_month` quota (pro 300, premium 1000).
- Scheduler job `ai_coach` (in `app/services/scheduler.py`). It runs with the other jobs, so `SCHEDULER_ENABLED=false` stops it. It acts once a week, on Monday from 09:00 local, per workspace on plans with `ai_coach`.
- Review and coach sends follow the 3A rules: standing authorization, first-batch review, quiet hours 10:00–20:00 local, 72-hour global per-contact cap, and the review request cap of one per contact per 90 days.

## 3. Migration verification on a staging copy of production

Do this on a copy of production, never on production itself first.

1. Restore the production backup into a new staging database (for example `talkforgrow_staging_release`). Do not restore over any existing staging database you use for QA.
2. Point `DATABASE_URL_SYNC` at the staging copy only.
3. Run `alembic current` (expect 0014), then `alembic upgrade head` (to 0015), then `alembic current` (expect 0015).
4. Check the `max_templates` values (section 1, step 3). Check that the other quota keys and the plan prices are unchanged. Compare a few rows against the backup.
5. Count rows before and after for `plans`, `tenants`, `whatsapp_templates` and `onboarding_items`. The counts must match. Migration 0014 only changes `plans.quotas`; migration 0015 only adds the three `autopilot_*` tables, which must be empty after the upgrade.
6. Run the downgrade of 0015 on the staging copy, then the upgrade again. Both must finish without error. Expected result of the 0015 downgrade: the three `autopilot_*` tables are dropped (this is the autopilot history; see section 5). Then downgrade 0014 and upgrade to 0015 again. The 0014 downgrade removes the `max_templates` key from every plan and nothing else changes.
7. Run the backend smoke checks (section 4) against the staging copy.

**Stop and do not deploy** if any step fails, or if the plan prices or other quota values differ from the backup.

## 4. Smoke-test checklist after deploy

Run on production with a test workspace per plan (or your own workspace on each plan). Note the result of each item.

**All plans**
- [ ] Log in, dashboard loads, no error banner.
- [ ] No HTTP 402 responses and no console errors on the pages the plan includes. A page the plan does not include must not call a gated API at all (check the network tab).
- [ ] Public pricing page shows the four plans with the O7 copy, and "Coming soon" beside outcome billing only (revenue autopilot is no longer marked "Coming soon", Phase 3A).
- [ ] Contacts list, inbox and one broadcast draft work.

**Free and trial**
- [ ] Gated pages (ROI, owner briefing, AI actions, onboarding, revenue autopilot) show the upgrade card, and do not call gated APIs (check the network tab).
- [ ] Creating templates works up to 10 and the 11th is blocked with "Your plan allows 10 templates. Upgrade your plan to add more."

**Starter**
- [ ] Same gated-page check as Free, for the features Starter does not include.
- [ ] Template limit is 10.

**Growth (shown as Pro)**
- [ ] Plan name shows "Pro" everywhere the public site and dashboard show it.
- [ ] Template limit is 25. Existing plan price and quotas are unchanged.

**Pro (shown as Premium)**
- [ ] Onboarding opens, a run can start, and an AI FAQ draft appears (or the retry card appears if the AI is unavailable).
- [ ] Template limit is 50.

**Premium (shown as Premium Plus)**
- [ ] Outcome billing shows "Coming soon" and is not switched on. Revenue autopilot is on (Phase 3A); see the revenue autopilot checks above.
- [ ] Template limit is 100.
- [ ] Renewal of the current plan from billing works (quote and checkout are not refused with 403).

**Scale and enterprise (hidden)**
- [ ] A new purchase of a hidden plan is refused with "This plan is not available yet." (O6).
- [ ] The workspace's current hidden plan can still be renewed (O6).

**Owner briefing**
- [ ] Hour picker offers 06:00 to 23:00 only.
- [ ] Enabling the briefing without the opt-in box is refused.

**Revenue autopilot (Phase 3A; premium workspace)**
- [ ] `/dashboard/revenue-autopilot` loads for the premium owner. The header shows "On the table" and "Recovered this month". Only owners and admins see the page.
- [ ] Approving a play creates one first-batch review. Nothing is sent at approval. Approving the review lets the next scheduled run send within the caps.
- [ ] The global "Pause all" switch stops every send while it is on. Turning it off resumes the plays.
- [ ] A customer who has opted out, or who has no WhatsApp opt-in, is never messaged by autopilot.
- [ ] `/dashboard/roi` shows "Recovered by autopilot" for the premium workspace only.

**Revenue autopilot, other plans**
- [ ] Starter, Growth and Pro owners see the upgrade prompt on `/dashboard/revenue-autopilot`, and the page makes no `/revenue-autopilot/` call (check the network tab). The ROI page shows no autopilot block.
- [ ] `/pricing`: revenue autopilot is listed on Premium Plus without "Coming soon". Outcome billing still shows "Coming soon".

## 5. Rollback plan

**Trigger a rollback** if a paying customer cannot use the product, the database has errors, or the migration result in section 1 step 3 fails.

Rollback is in this order:

1. **Stop new work:** stop the backend, or set `SCHEDULER_ENABLED=false` and restart, so no onboarding go-live, broadcast, template submission or revenue autopilot send runs during the rollback.
2. **Redeploy the previous backend and frontend builds** (the Phase 2E commit `1648f56`, or the last release tag you deployed).
3. **Decide on the database:**
   - **Preferred:** restore the backup taken in section 1 step 1. This returns the database exactly to its state before the release. Accept that any data written after the backup is lost, and tell owners.
   - **Alternative, phase 3B only:** downgrade migration 0016 with `alembic downgrade 0015`. This drops `messages.transcript` and `transcript_lang` (**voice transcripts are lost**), drops `coach_reports` and `coach_suggestions` (**coach reports and their decisions are lost**), and removes the `voice_minutes_per_month` quota and the `voice_notes`, `review_engine` and `ai_coach` keys from the plans. Downgrade has no refusal rule; take a backup first if the transcripts matter.
   - **Alternative, phase 3A only:** downgrade migration 0015 with `alembic downgrade 0014`. This drops the `autopilot_plays`, `autopilot_sends` and `autopilot_snapshots` tables. **It is not data-safe for autopilot history:** the send records and the attribution figures are lost. Payment links, orders, contacts and messages are not touched, because autopilot only reads and records against them. Old code does not read these tables, so nothing else breaks. Tell owners that the revenue autopilot history is gone.
   - **Alternative, older phases:** downgrade migration 0014 with `alembic downgrade 0013`. This is safe for data: the downgrade only removes the `max_templates` key from the `plans.quotas` JSON. It does not delete templates, items, broadcasts or payments.
4. **Refusal rules for the downgrade:** migration 0014's downgrade has **no refusal rule**. It always runs. This is deliberate: the old code does not read `max_templates`, so it is safe to remove. Do not add a guard that blocks the downgrade unless the old code is changed to read the key. Migration 0015 has no refusal rule either; it drops only the autopilot tables, as described above.
5. After the rollback, run the smoke checks in section 4 for the plans that matter most, and confirm `alembic current` shows the expected revision.

**Known effect of a rollback:** templates created after the release stay in the database. Old code does not limit template creation, so nothing is blocked after a rollback.

## 6. Customer notice: Growth renamed to Pro

Send this only after the smoke tests pass. Use the owner's name if you have it. Keep it short.

**Email subject:** Growth is now called Pro

Hi {{name}},

Our Growth plan is now called Pro. Nothing else changes: the price is the same, the features are the same, and your limits are the same. Your plan and your billing carry on as before, with no action from you.

If you have any questions, reply to this email.

Thanks for growing with us,
TalkForGrow

**WhatsApp text (short form):**

Hi {{name}}, a quick note from TalkForGrow: our Growth plan is now called Pro. Same price, same features, same limits. No action needed.

Do not promise anything beyond this text. Do not mention the other plan renames unless you have confirmed them in this release.

## 7. What is not in this release

- No change to plan prices or existing quotas (other than adding `max_templates`).
- No change to the Meta webhook or the Embedded Signup flow beyond what is in the release notes.
- Razorpay keys and mode are not changed by this release.
- Revenue autopilot does not bill anyone. It is shown on the ROI dashboard only. Outcome billing stays "Coming soon".
- Autopilot never creates payment links. It only reminds about links that already exist. It sends only through the tools executor, the send eligibility rules and the WhatsApp messaging layer. It is off until a workspace owner approves a play.
