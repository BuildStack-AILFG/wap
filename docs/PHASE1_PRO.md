# Phase 1 (+1.1): owner daily briefing on WhatsApp + ROI dashboard

Branch: `feature/pro-phase1`, created from `217b240` (Phase 0 + 0.1). Not pushed, not merged, not deployed.

Two Pro features, both gated by feature key (`owner_briefing`, `roi_dashboard`), never by plan id or name. Starter and the internal plan `growth` (display "Pro") get 402 on the new routes. The internal plans `pro` (display "Premium") and `premium` (display "Premium Plus") include both. No existing plan's prices, quotas, public/hidden status or behaviour changed, and `plan_catalog.py` is untouched in this phase.

## Files changed

Backend

| File | Change |
| --- | --- |
| `backend/app/services/roi.py` | New. Tenant-scoped aggregate queries and `summary()`, shared by the ROI page and the briefing. |
| `backend/app/services/briefing.py` | New. Opt-in, platform sender, once-a-day ledger with one retry (30-minute gap), STOP handling, platform-number message handler, in-app notice. |
| `backend/app/api/growth.py` | New. `GET /api/analytics/roi`, `GET/PUT /api/analytics/roi/settings`, `GET/PUT /api/briefing/settings`. |
| `backend/app/services/whatsapp/inbound.py` | Messages on the platform number are intercepted before tenant routing. |
| `backend/app/core/config.py` | Five platform settings (below). |
| `backend/app/services/scheduler.py` | One stat key and one call to `briefing.send_due` in `tick()`. |
| `backend/app/main.py` | Registers `growth_router`. |
| `backend/app/api/analytics.py` | `/notifications` adds the briefing failure notice, only for plans with `owner_briefing`. |
| `backend/tests/test_phase1.py` | New. 35 tests. |
| `backend/tests/test_team_hub.py` | One existing test now freezes the team hub clock (see Known issues). No assertion changed. |

Frontend

| File | Change |
| --- | --- |
| `frontend/src/app/dashboard/roi/page.tsx` | New ROI page. |
| `frontend/src/components/dashboard/OwnerBriefingTab.tsx` | New settings tab (toggle, number, send time, opt-in, last status, message example). |
| `frontend/src/app/dashboard/settings/page.tsx` | "Owner briefing" tab, managers only. |
| `frontend/src/components/dashboard/UpgradeGate.tsx` | `/dashboard/roi` → `roi_dashboard` route gate. |
| `frontend/src/components/dashboard/navConfig.ts` | ROI nav item under Sales. |
| `frontend/src/components/ui/charts.tsx` | `Funnel` steps accept an optional `title` (tooltip). |
| `frontend/src/lib/api.ts` | Types and `roi` / `briefing` clients. |

Docs: this file.

## Migrations

None. Briefing state lives in `tenants.settings["owner_briefing"]`, ROI settings in `tenants.settings["roi"]`. Alembic head is still **`0011`** (single head).

## Platform configuration (env)

Used only by the owner briefing. Unset means nothing is sent, owners see a notice, and platform-number messages are ignored.

| Variable | Default | Meaning |
| --- | --- | --- |
| `PLATFORM_WA_PHONE_NUMBER_ID` | empty | Phone number id of TalkForGrow's own WhatsApp number (not a workspace's). Also used to recognise platform-number messages. |
| `PLATFORM_WA_ACCESS_TOKEN` | empty | Access token for that number. Never logged, never returned by an API. |
| `PLATFORM_BRIEFING_TEMPLATE_NAME` | `daily_business_summary` | Template name as approved in Meta. |
| `PLATFORM_BRIEFING_TEMPLATE_LANGUAGE` | `en` | Template language code. |
| `PLATFORM_BRIEFING_TEMPLATE_APPROVED` | `false` | Set to `true` only after Meta approves the template. |

## Meta template to submit

- **Name:** `daily_business_summary`
- **Category:** UTILITY
- **Language:** English (`en`)
- **Body** (exact, as stored in `briefing.TEMPLATE_BODY`):

```
Good morning {{1}}, here is your TalkForGrow summary for {{2}}.

Chats and leads: {{3}}
Replies: {{4}}
Campaigns: {{5}}
Payments: {{6}}
Waiting for your reply: {{7}}

Open your dashboard for the full report.
```

- **Sample values** (Meta needs these for review):
  1. `Asha`
  2. `17 Dec 2026`
  3. `24 chats, 9 new leads, 3 hot`
  4. `AI 41, team 12`
  5. `180 sent, 171 delivered, 96 read`
  6. `6 links sent, 4 paid, ₹18,500 collected`
  7. `Karan, Priya, Meena`
- **Button:** one URL button, text `Open dashboard`, URL `https://talkforgrow.in/dashboard/roi`. The URL is fixed in the template.

Variables {{3}}–{{6}} hold values only; the labels are in the body text. Each variable is one line (Meta rejects newlines inside a variable). A test checks the body has seven variables and the values have no newlines.

## How the briefing works

- **Opt-in first.** The owner's number and the time of opt-in are saved. The opt-in is tied to that number, so changing the number needs a fresh opt-in. Unticking the box withdraws consent, and the server refuses to save the briefing as on without an opt-in. Nothing is sent before opt-in.
- **Send time.** The chosen hour, in the workspace's timezone (default Asia/Kolkata). The report covers the previous local day. The waiting list is taken at send time.
- **Channel.** WhatsApp only, from the platform number, as the one approved template. No free text, no other channel.
- **Once a day.** After a success nothing else goes out that local day. The attempt is recorded as `pending` before the call to Meta, so a crash can't cause a second send.
- **Failure and the one retry.** If the platform sender is missing, the template is not approved, or Meta refuses, the attempt is recorded with its reason, and the owner sees `Daily briefing could not be sent: <reason>`. There is exactly one retry, and it waits **at least 30 minutes** after the failed attempt (`BRIEFING_RETRY_AFTER_MINUTES = 30`). Before that gap the scheduler records `retry_wait` and sends nothing. After the retry the day is closed.
- **STOP.** An owner's reply of STOP, UNSUBSCRIBE, BAND KARO or BANDKARO (case, punctuation and extra spaces ignored) on the platform number switches the briefing off and records `opted_out_at` for each workspace with that owner number. Turning it on again needs a fresh opt-in.

## Platform-number inbound

Meta delivers the platform number's messages to the existing platform webhook, `POST /api/webhooks/whatsapp`. Signature verification is unchanged.

- If `PLATFORM_WA_PHONE_NUMBER_ID` is set and a `messages` change comes from that number, `inbound.ingest` hands it to `briefing.handle_platform_messages()` and does nothing else with it.
- That handler acts only on STOP variants from an owner. It creates **no** contact, conversation or message rows, for any workspace. Tests check this.
- Messages on a workspace's own number are routed exactly as before. A STOP from an owner on a tenant number does not touch the briefing.
- If the platform number is unset, the platform path is never taken, and the existing behaviour (unknown phone numbers are ignored) applies.

## ROI definitions

All computed from existing data, whole local days, tenant-scoped.

- **Conversations:** distinct chats with an inbound message in the range.
- **New contacts:** contacts created in the range. Shown as "New contacts" in the funnel, with a tooltip. Hot leads are contacts scored `hot` in the range, shown separately.
- **Funnel:** conversations → new contacts → deals created → deals won → payment links paid.
- **Collected:** sum of payment links paid in the range (by `paid_at`), split by `payment_links.source`. NULL source shows as "Unattributed".
- **AI impact:** AI replies (outbound, `sender_type = ai`, not failed). Handoff rate: chats with a team reply ÷ chats with an inbound message. Hours saved = AI replies × minutes per reply ÷ 60, labelled as an estimate. Minutes per reply: workspace setting, default 2, allowed 0.5–30.
- **Broadcasts:** sent, delivered and read counts from recipient timestamps in the range. Per campaign: its own totals, plus ₹ from paid links tagged with that broadcast.

## How to test locally

Backend (test DB on port 55432 only, never the dev DB):

```powershell
cd C:\talkforgrow\wap\backend
$env:TEST_DATABASE_URL = "postgresql://postgres:postgres@localhost:55432/wa_test"
.\.venv\Scripts\python.exe -m pytest tests/test_phase1.py -q
.\.venv\Scripts\python.exe -m pytest -q
```

Frontend:

```powershell
cd C:\talkforgrow\wap\frontend
npx tsc --noEmit
npx eslint src/app/dashboard/roi/page.tsx src/components/dashboard/OwnerBriefingTab.tsx src/components/dashboard/navConfig.ts src/components/dashboard/UpgradeGate.tsx src/app/dashboard/settings/page.tsx src/lib/api.ts src/components/ui/charts.tsx
```

Manual: on a Premium workspace, Settings → Owner briefing → tick the opt-in and enable → Save. A real send needs the platform env vars and an approved template; otherwise the notice appears. The ROI page is `/dashboard/roi`; on Starter or Pro it shows the upgrade gate.

## Test results

Backend, test DB, final code:

- `tests/test_phase1.py`: **35 passed**.
- Full suite: **252 passed, 0 failed** (217 existing + 35 new).

Frontend (final code): `npx tsc --noEmit` **exit 0**; `npx eslint` on the changed files **exit 0**.

Not verified: the pages were not opened in a browser, and the dev DB was not migrated or touched.

## Known issues

- **`summary_hour` 0 is coerced to 9.** `team_hub.hub_settings()` uses `int(cfg.get("summary_hour", 9) or 9)`, so a saved hour of 0 (midnight) becomes 9. Behaviour is unchanged in this phase, to be decided later. This is why `test_daily_summary_only_inside_the_window` now freezes the team hub clock at 12:00 IST: it passes regardless of the time of day, and does not depend on the hour-0 behaviour.

## Plan display names (report only, nothing changed)

Plan ids, display names and visibility, compared with `main`:

| id | display name now | is_public now | on main |
| --- | --- | --- | --- |
| free | Free | false | "Free", false |
| trial | Free trial | false | "Free trial", false |
| starter | Starter | true | "Starter", true |
| growth | **Pro** | true | "Growth", true |
| pro | **Premium** | true | not on main (added in Phase 0) |
| premium | **Premium Plus** | true | not on main (added in Phase 0) |
| scale | Scale | false | "Scale", false |
| enterprise | Enterprise | **false** | "Enterprise", **true** |

Changed versus main:
1. `growth`: display name "Growth" → "Pro".
2. `enterprise`: is_public true → false (no display-name change).
3. New on this branch: `pro` ("Premium") and `premium` ("Premium Plus"), both public.

The frontend's static fallback (`frontend/src/lib/site/plans.ts`) matches: Growth → Pro, new Premium and Premium Plus entries, and the Enterprise entry removed.

## Deviations from the spec

1. **Leads → "New contacts".** The spec said "contacts with lead fields/score". The number is contacts created in the range; the label and tooltip say so.
2. **Template approval.** The code can't ask Meta whether the template is approved. `PLATFORM_BRIEFING_TEMPLATE_APPROVED` must be set by hand after approval.
3. **Route file.** The ROI route is `GET /api/analytics/roi` as specified, implemented in `app/api/growth.py` to keep Phase 1 in one place.
4. **No migration.** Allowed "only if needed"; none was needed.
5. **Breakdown names.** Source labels: Inbox, Broadcast, Automation, Follow-up, AI agent, Manual, Unattributed.

## Open questions

1. **STOP needs the platform number to exist.** The routing is in place and tested, but it only fires once `PLATFORM_WA_PHONE_NUMBER_ID` is set and Meta delivers that number's messages to the platform webhook.
2. **Platform number and template.** Is the platform number set up, and has `daily_business_summary` been submitted to Meta with the body and button above? Until both are true, the briefing only shows a notice.
3. **Dev DB.** Migrations `0009`–`0011` are still not applied to the dev DB. Phase 1 adds no migration.

## Not deployed

Nothing pushed or merged. Commit on `feature/pro-phase1`: "Phase 1 + 1.1: owner WhatsApp briefing + ROI dashboard (not deployed)".
