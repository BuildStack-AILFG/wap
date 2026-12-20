# Phase 2A: AI tools layer + template autopilot

Branch `feature/pro-phase2a`, created from `feature/pro-phase1` (4c389cc). Not pushed, not merged, not deployed.

Gated only by the feature key `template_autopilot` (internal plans `growth` (Pro) gets 402; `pro` (Premium) and `premium` (Premium Plus) get 200). The `roi_dashboard` key guards the ROI tool. No plan's prices, quotas, names, visibility or behaviour changed.

## Migration

- `0012_ai_tools_and_approvals` (down revision `0011`). Single head: `0012`.
- New tables only: `ai_action_log`, `ai_pending_actions`. Nothing existing is altered.
- Deviation: `ai_pending_actions` has one extra column, `result` (JSON), so a repeated approve returns the stored answer without running again.

## Files

Backend
- `app/models/ai_action.py` (new): the two tables. Registered in `app/models/__init__.py`.
- `alembic/versions/0012_ai_tools_and_approvals.py` (new).
- `app/services/tools/core.py` (new): the executor. `ToolSpec`, `Actor`, `ToolResult`, `REGISTRY`, `execute`, `approve`, `reject`, `mask_args`, `record_blocked`.
- `app/services/tools/builtin.py` (new): the built-in tools (below).
- `app/services/tools/__init__.py` (new).
- `app/services/template_autopilot.py` (new): house rules, AI draft with one correction, rejection fix, caps.
- `app/api/ai_actions.py` (new): `/api/ai-actions/*` and `/api/templates/autopilot/*`.
- `app/services/whatsapp/inbound.py`: after a REJECTED status is stored, `_autopilot_after_rejection` runs. It is a no-op unless the plan has `template_autopilot`. Any failure is logged and the webhook still succeeds. Also adds the module `logger`.
- `app/main.py`: registers the two routers.

Frontend
- `src/app/dashboard/ai-actions/page.tsx` (new): autopilot mode, Write with AI draft, approvals, activity log.
- `src/lib/api.ts`: types and `aiActions` / `autopilot` clients.
- `src/components/dashboard/UpgradeGate.tsx`: `/dashboard/ai-actions` → `template_autopilot`.
- `src/components/dashboard/navConfig.ts`: "AI actions" item under Sales.

Tests
- `tests/test_phase2a.py` (new): 30 tests.
- `tests/test_phase1.py`: two Phase 1 tests now use a real "today" (see Test results).

## Tools

Risk: read = no side effects; write = changes our data but sends nothing to customers; costly = sends to customers, always needs approval.

| Tool | Risk | Feature | Min role | What it wraps |
| --- | --- | --- | --- | --- |
| `get_roi_summary` | read | roi_dashboard | agent | `services/roi.py` `summary` |
| `list_templates` | read | none | agent | template table, filtered by status |
| `get_template` | read | none | agent | template table |
| `list_broadcasts` | read | none | agent | broadcast table |
| `draft_template` | write | template_autopilot | agent | `template_autopilot.generate` + `validate_template`; saves a draft |
| `submit_template` | write | template_autopilot | admin | `services/whatsapp/templates.submit_template` |
| `send_broadcast` | costly | none | admin | same quota check and start path as the existing start route |

Not built in this phase (named in the plan, not implemented): `list_segments`, `preview_segment`, `create_segment`, `get_ai_agent_settings`, `update_ai_agent_settings`, `add_knowledge_text`, `create_broadcast_draft`.

## How approvals work

- `execute()` validates input (extra fields refused), checks the feature key, checks role for user actors, then either runs the tool or, for `costly` tools (or when forced), saves a pending action with a summary and estimated cost. Nothing runs before approval.
- Pending actions expire after 24 hours. An expired approval never runs.
- `approve()` locks the row, checks role again, and marks it `approved` before running. A second approve during or after the run returns the first answer, or "already running". The action can't run twice.
- `reject()` marks it rejected; a rejected or executed action can't be run.
- Every call writes one `ai_action_log` row. Phone numbers in text are masked to their last two digits; keys named like `api_key`, `token`, `secret`, `phone` are replaced by `***`.
- Handlers run inside a savepoint, so a failing handler cannot undo the approval lock or the log. Errors come back as typed codes (`unknown_tool`, `invalid_input`, `feature_not_included`, `forbidden`, `not_found`, `not_pending`, `expired`, `in_progress`, `not_allowed`, `internal`, plus tool-specific codes). Nothing raises to the caller.

## Autopilot rules

Checked in code on every AI draft. If a rule fails, the model gets one correction with the broken rules named. If it still fails, the draft is not saved.

- Category is UTILITY or MARKETING. An offer can't be UTILITY; a transactional message can't be MARKETING.
- No placeholder at the very start or end of the body; no two placeholders next to each other.
- Every placeholder has a sample value; no sample value contains a newline.
- Body at most 1024 characters; footer at most 60.
- No URL shorteners (bit.ly, tinyurl, t.co, goo.gl, rb.gy, cutt.ly, is.gd, ow.ly).
- No misleading or prohibited wording (a short list: "guaranteed returns", "lottery", "you have won", "risk free", "100% guaranteed"). This is a keyword list, not a full policy review.

Rejection handling (only for tenants with `template_autopilot`):
- The rejected template is rewritten keeping its purpose and category, saved as a draft named `<base>_v<n>`, and submitted.
- Mode `ask` (default): the submit waits in "Waiting for your approval". Mode `auto`: it is sent to Meta directly. Mode is saved in `tenants.settings["template_autopilot"]`.
- Caps: 2 automatic fixes per original template; 10 fixes started per tenant per UTC day. When a cap is hit, the attempt is logged with `attempt_cap` or `daily_cap` and nothing is drafted. The attempt is counted before it runs.
- Deviation: the counters live in tenant settings (not in the action log), because the log stores masked args and an ID would be masked.

## Routes (all gated by `template_autopilot`)

- `GET /api/ai-actions/pending`, `POST /api/ai-actions/{id}/approve`, `POST /api/ai-actions/{id}/reject`, `GET /api/ai-actions/log`: managers only. Approve/reject return 200 on success, 404 for unknown, 409 otherwise.
- `POST /api/templates/autopilot/draft` (writers): AI draft, saved as draft only.
- `GET` and `PUT /api/templates/autopilot/settings` (managers): mode `ask` or `auto`, plus today's count.

## Test results

Backend, test DB (`wa_test`, port 55432), final code:
- `tests/test_phase2a.py`: **30 passed**.
- `tests/test_phase1.py`: 35 passed.
- Full suite: **282 passed, 0 failed** (second run; see the flaky note below).

Flaky note: one earlier full run failed once with an intermittent SQLAlchemy error in `tests/test_phase0_1.py::test_followup_ai_step_runs_on_starter`. It passes alone and in the rerun. I have not found its cause.

Frontend (final code): `npx tsc --noEmit` exit 0; `npx eslint` on the changed files exit 0.

Not verified: the AI actions page has not been opened in a browser.

## Deviations and decisions

1. **Fewer tools.** 7 of the 14 planned tools. The rest are listed above and need a follow-up.
2. **Frontend placement.** "Write with AI" and the autopilot mode live on a new AI actions page, not on the Templates page. That avoids editing the large Templates page in this phase.
3. **Notifications.** No new in-app notification system. The AI actions page and its log show attempts, caps and approvals.
4. **Briefing.** The "templates fixed/rejected" item is not added to the owner briefing. It would change the approved briefing template's variables, so it is skipped as the spec allowed.
5. **Approval reuse.** An approved, then failed, action is marked `failed` with its error and is not retried automatically.
6. **Tenant reload.** The executor reloads the tenant after each commit. Without this, async code reads expired attributes and fails. This is inside the new code only.
7. **Changed Phase 1 tests (this branch).** `test_missing_platform_sender_shows_a_notice_and_uses_no_other_channel` and `test_failed_send_gets_one_same_day_retry_then_stops` failed in the full suite. The cause was the clock: they ran at a fixed date (18 Dec 2026), and the in-app notice is shown only for today and yesterday by the real clock, which is now 20 Dec. They now use today's 10:00 IST (`live_now()`). Their assertions are unchanged. These tests were written earlier in this same branch series, not on main. Please check you are happy with this.
8. **Test-data fix.** The webhook de-duplicates on a globally unique key, so the rejection tests give each rejection a unique Meta ID and reason.

## Open questions

1. Should the AI be allowed to submit templates in `auto` mode at all, given Meta quality risk? Mode defaults to `ask`.
2. Should the remaining seven tools be built next, or should the frontend be moved onto the Templates page first?
3. The keyword rules are a first pass. Is a stricter list needed before real use?
4. The flaky `test_followup_ai_step_runs_on_starter` needs a root-cause pass.

## Not deployed

Nothing pushed or merged. Commit on `feature/pro-phase2a`: "Phase 2A: AI tools layer + template autopilot (not deployed)".
