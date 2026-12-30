# Release candidate: phases 0–3C + hotfix + main (not deployed)

Branch `release/pro-aaas`. Not pushed, not deployed, not merged to `main`.

## What is included

- Phases 0 to 3B (earlier commits on the release chain), including the 3B.1 test-isolation and diagnostics work.
- Hotfix `hotfix/followup-on-conflict` (`56c7109`): follow-up enrollment uses the literal `ON CONFLICT ... WHERE status = 'active'` predicate, so the partial index is inferred under Postgres generic plans. Merged as `3b5908c`.
- `origin/main` (`998e356`, reconnecting a disconnected WhatsApp number). It is in the history through the hotfix branch.
- Phase 3C (`065f934`):
  - AI pauses after an owner reply, from the inbox or from the WhatsApp Business app on a coexistence number. Default 12 hours; Resume AI in the inbox. Autopilot skips paused contacts. Available on all plans.
  - Business-scope, health and regulated-commerce guards. All plans; they only act in the workspaces they apply to.
  - The team-hub summary-hour fix (`or 9` bug): an explicit hour 0 is kept.
- Test fix: `test_migration_0016_is_the_single_head` now expects `0017` and still checks the 0016 chain (approved).
- Release-branch copy of `test_team_hub.py::test_daily_summary_only_inside_the_window` kept as it was before the hotfix merge (`0b73639`). The hotfix side used `datetime` and `timezone` without importing them.

## Guard design (Phase 3C)

**Scope (2A).** Each customer message is classified before the AI runs.
- Rules first. Out-of-scope wording with no business wording is `out`. Business wording (greetings, prices, timings, bookings, orders, payments, Hindi and Hinglish equivalents) is `in`.
- The model is asked only when the rules are unsure. Button replies to our own messages are always `in`.
- With no AI key, or a model error, an unsure message stays `in`.
- `out` gets a short refusal in English, Hinglish or Hindi, and no generation.
- The AI's own reply is also checked. Code or off-business content is replaced with the refusal.

**Health (2B).** Applies when the workspace is a clinic or its `health_business` setting is on.
- Symptom, medicine, dosage, side-effect and test-result questions get a fixed safe reply, a `needs-human` label and an AI pause.
- Emergencies (chest pain, breathing trouble, heavy bleeding, unconsciousness, self-harm) get 112 guidance and an urgent handoff.
- Dosage or medicine advice in the model's reply is blocked and handed to staff.
- "Report ready?" and appointment questions are answered normally. Only medical-advice questions hand off.

**Regulated commerce (2C).** In health workspaces, restricted products are not sent.
- A product is restricted when the owner sets `restricted` on it, or when its name, category or description has a medicine keyword.
- Catalog and collection sends go through one check in `commerce.send_attachment`. That covers the catalog route and custom replies. Catalog-button broadcasts are skipped.
- Checkout payment links are refused when the order has a restricted item.
- Flow payment-link nodes and autopilot payment reminders see only the link description, so they are blocked on a medicine keyword in that description.
- The AI tools have no catalog or payment-link tool, so they cannot send either.

## Test runs

Full backend suite on `wa_test` (`localhost:55432`), `PYTHONIOENCODING=utf-8`:

| Run | Start (UTC) | End (UTC) | Result |
|---|---|---|---|
| 1 | 2026-12-30 13:47:09 | 13:51:37 | 506 passed |
| 2 | 13:51:37 | 13:55:59 | 506 passed |
| 3 | 13:55:59 | 14:00:19 | 506 passed |

- Phase 3C tests: `backend/tests/test_phase3c_guards.py` (43 tests, including English, Hindi and Hinglish examples, the false-positive list, and a fixture count showing 4 of the fixture messages needed a model call; everything else was decided by rules).
- Alembic: single head `0017`. Fresh-database round trip on a throwaway database (`wa_roundtrip` on `wa_test`, dropped afterwards): upgrade to `0017`, downgrade to `0008`, upgrade to `0017`.
- Frontend: `npx tsc --noEmit` exit 0. `npx eslint` on the changed files (inbox page, onboarding page, `api.ts`) exit 0.

## Browser QA

Fresh `wa_qa` on `localhost:55433`, migrated to head and seeded. Frontend production build on `localhost:3100`, backend on `localhost:8100`, fake Meta on `127.0.0.1:8099`. Script: `qa/release.mjs` (reads `QA_PASSWORD` from the environment). Screenshots and `results.json` in `docs/qa/release/`.

Passed (11):
- Inbox: an owner reply shows "AI paused — you replied"; Resume AI clears it.
- ROI, revenue autopilot, AI coach, AI actions and onboarding pages load on the Pro plan.
- Reviews card shows on AI actions on Premium.
- Voice banner is hidden on Starter.
- AI coach is gated on Starter.
- 0 console errors across the three plans checked.

### Voice transcript, Compass icon and guard card (last round)

- `qa/phase3b_voice.py` now reads the backend URL from `QA_API_URL` (default `http://127.0.0.1:8000`). On the QA stack it ran with `QA_API_URL=http://127.0.0.1:8100` and returned webhook status 200. The stored voice message has the transcript "Do you have the Saturday batch timings?".
- `qa/voice_guard_check.mjs` (5 checks, all passed, 0 console errors):
  - Sidebar shows the Set up with AI item. Screenshot `60_`; the Compass shows on the dashboard "Set up with AI" card, and the sidebar item sits below the crop.
  - Inbox shows the voice transcript on Premium (`61_`).
  - AI coach shows the "Guard replies, last 7 days" card, and the guards API returned 200 (`62_`). The counts are 0 because the fresh QA database has no guard traffic.
- Guard card on the AI coach page: `GET /api/ai-coach/guards` (Pro-plan feature `ai_coach`, manager only) counts guard replies in the last 7 days from the stored markers: out-of-scope refusals, health handoffs (plus emergencies), blocked output and blocked commerce. Covered by `test_guard_card_counts_the_last_seven_days`, which also checks that a marker outside the window is not counted.
- Blocked commerce counts only the checkout refusal sent to the customer (marker `guard:commerce_blocked`). Refused catalog sends, broadcast skips and flow payment-link skips do not write a chat message, so they are not counted yet.

Full backend suite, once: 507 passed (14:54:07–14:58:24 UTC). `npx tsc --noEmit` exit 0. `npx eslint` on the changed files exit 0.

### Onboarding: "Start setup" and the health toggle (re-checked)

The earlier smoke reported that "Start setup" did not create a run. I re-ran it on a freshly rebuilt `wa_qa` (migrated, seeded, production build on `localhost:3100`, backend on `localhost:8100`) for the premium and pro workspaces (`qa/onboarding_check.mjs`):

- Click "Start setup" → `POST /api/onboarding/runs` returned **201**. The next `GET /api/onboarding/current` returned the new run. Console: 0 errors. Both runs moved to `running` at 50% (the fake AI suggested an industry).
- The earlier "no run" result was not reproduced. The earlier smoke checked for the toggle about 3 seconds after the click, did not wait for the run to load, and silenced click errors. It did not record the request, so its exact cause cannot be proven now.
- Not a plan gate, role or account problem: both workspaces are owners, and the setup and toggle render for premium and pro. No code change was needed, so no fix commit.

End-to-end onboarding in the browser (`qa/onboarding_e2e.mjs`, 18 checks, all passed, premium and pro). It used the runs created by the check above, so the click was not repeated here:

- Health toggle starts off, with no prescription note.
- Turning it on → `PUT /api/ai/health-business` 200, and the note "Prescription medicines can't be sold on WhatsApp" appears.
- Industry set to Clinic → `POST /api/onboarding/runs/{id}/industry` 200.
- After a reload the toggle is still on and the note still shows. 0 console errors.
- Screenshots: `docs/qa/release/50_` to `54_` (before and after the Start setup click, the run card, health on, after reload).

### Hotfix branch check

- `git diff --stat origin/main..hotfix/followup-on-conflict` shows **three** files, not two: `backend/app/services/followups.py` (7 lines), `backend/tests/test_followups.py` (29 added lines) and `backend/tests/test_team_hub.py` (5 lines). The team hub change is the approved "include the fix" test change (it patches the team hub's clock to a fixed time).
- `origin/main`'s `test_team_hub.py` has the `datetime` and `timezone` imports, and it passes 7 of 7 when run on its own. The missing-import error I hit came from my earlier conflict resolution on the release branch, which I already fixed (`0b73639`). So no import-fix commit was needed on the hotfix branch.
- Full suite on the hotfix branch (`C:\talkforgrow\wap-hotfix`, `hotfix/followup-on-conflict` at `56c7109`): **187 passed, 0 failed**, 14:32:15–14:33:58 UTC. The hotfix worktree has an untracked `docs/HOTFIX_FOLLOWUP_ON_CONFLICT.md`, left uncommitted as before.

Not in the smoke list: the ROI, revenue autopilot and AI actions pages were only checked for loading, not for their contents.

QA-only setup changes (not in the repo):
- `CORS_ORIGINS` includes `http://localhost:3100` on the QA backend.
- `GRAPH_API_BASE=http://127.0.0.1:8099` on the QA backend (fake Meta).
- WhatsApp account rows in `wa_qa` set to `connected`. The seed leaves them as `error`, which made the inbox show "Connect a WhatsApp number".

## Environment variables and settings

- No new backend environment variables.
- Tenant settings:
  - `ai_pause_hours` (1–168, default 12): how long the AI stays quiet after an owner reply.
  - `health_business` (boolean): turns on the health guards and the regulated-commerce block. Set from the AI settings endpoint `PUT /api/ai/health-business`. Also true for clinic onboarding runs.
- Product flag `restricted` (owner-set, on `PATCH /api/commerce/products/{id}` and create).
- QA only: `CORS_ORIGINS`, `GRAPH_API_BASE`, `NEXT_PUBLIC_API_URL`, `QA_PASSWORD`.

## Migration chain

Single line from `0001` to `0017`. Head: `0017` (`0017_ai_pause_and_guards.py`, additive: `conversations.ai_paused_until`, `products.restricted`). Round trip verified as above.

## Actions for you (not done here)

- Review and decide whether to push `release/pro-aaas`, and whether to merge it to `main`. Nothing has been pushed or merged.
- Run migration `0017` on any database that will receive this release.
- Decide whether the hotfix is already deployed. Its deployment status is not verified here.
- Turn on Health business for clinic workspaces, and mark medicine products as restricted.
- Check the team-hub summary-hour change on a real workspace (hour 0 is now kept).

## Known gaps

- Browser checks listed under "Not run" above.
- The collection send is refused whenever any visible restricted product exists in a health workspace, even when the collection holds only other items. This is deliberately conservative.
- Flow payment links and autopilot payment reminders match on the description only, because the flow and autopilot cannot see the order items behind a link.
