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

Not run (2):
- Health-business toggle and prescription note on the onboarding summary. The seeded workspace has no setup run, and "Start setup" did not create one in the browser. The API path is covered by the suite.
- Voice transcript in the inbox. `qa/phase3b_voice.py` posts to port 8000, and this QA backend runs on 8100. The transcript path is covered by the Phase 3B suite tests.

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
