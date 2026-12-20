# Phase 2C: onboarding entry points, review rules, PDF lists, tests, and end-to-end QA

Status: committed locally on `feature/pro-phase2c` (not pushed, not deployed, not merged to `main`). Push is blocked by GitHub (see open items).

## 1. Fixes done

| # | Spec item | What changed | Where |
|---|---|---|---|
| 1a | Entry after WhatsApp connect | After a successful connect (embedded or manual), workspaces with `playbooks` go to `/dashboard/onboarding?intro=1`. The onboarding page shows a short intro banner. Other plans see nothing new. | `frontend/src/app/dashboard/whatsapp/page.tsx`, `frontend/src/app/dashboard/onboarding/page.tsx` |
| 1b | "Set up with AI" card | Dashboard home card for `playbooks` workspaces (owner/admin). It stays until a go-live has been applied, and can be dismissed (stored in localStorage per workspace). | `frontend/src/app/dashboard/page.tsx` |
| 2 | AI call cap | `MAX_AI_CALLS_PER_RUN` is now a platform setting, `onboarding_ai_calls_per_run`, default **6** (`generate.ai_call_cap`, clamped 0 to 50). The six calls: 1 industry suggestion, 1 batch of FAQ drafts, and one per owner "Tell the AI what to change" request (documented in `onboarding/__init__.py`). Calls past the cap are skipped and the owner's answers are used. | `backend/app/services/onboarding/__init__.py`, `generate.py`, `app/api/onboarding.py` |
| 3 | FAQ review rule | "Apply everything" applies only FAQs that are ready or edited. FAQs still `needs_review` stay as drafts, and the result says "N FAQs left for review". Price and policy rules are unchanged (they still block). | `golive.py`, `frontend/src/app/dashboard/onboarding/page.tsx` |
| 4 | Template limits | Before go-live, templates beyond the workspace's template limit are marked "Won't fit your plan". **No plan defines a template limit today** (the quota keys are `max_automation_flows`, `max_broadcast_recipients_per_month`, `max_contacts`, `max_knowledge_sources`, `max_team_members`, `max_whatsapp_numbers`), so this is inactive until a limit is set. See open item O3. | `golive.py` |
| 5 | PDF price lists | `pypdf==7.4.2` added and pinned in `backend/requirements.txt`. Text only, max 10 pages, max 2 MB. Encrypted, scanned (no text layer), invalid, too large, or too long PDFs are rejected with a clear message. | `onboarding/inputs.py`, `requirements.txt` |
| 6 | Missing tests | Added: propose / accept / discard (never changes items until accepted); AI-change requests count against the cap; template submit under the autopilot daily cap during go-live (2 tests); one scheduler tick advancing a run to ready with a frozen clock and mocked AI; FAQ review rule; template limit; AI cap setting; PDF limits; requirements pin. | `backend/tests/test_phase2c_part1.py` |

## 2. Bugs found during QA and fixed

| # | Bug | Cause | Fix | Test |
|---|---|---|---|---|
| B1 | Onboarding never advanced past "queued" on the QA stack | `scheduler.tick()` ran jobs in one sequence. One job raised (a payment-link poll hit a `MissingGreenlet` error), so every job after it was skipped, including onboarding. | Each job now runs in `_job()`, which logs a failure and continues. | `test_a_failing_scheduler_job_does_not_stop_onboarding` |
| B2 | Owner could not confirm the industry once a run existed (dropdown empty), so go-live was impossible | `GET /onboarding/current` returned the industry list only when there was no run. | The industry list is always returned. | `test_industry_list_is_returned_while_a_run_is_in_progress` |
| B3 | "Turn on AI agent only" was disabled while any price or policy item was unreviewed, although the backend allows it | The page applied the "Apply everything" rule to both buttons. | Split: AI-only needs ready + confirmed industry + manager; Apply everything also needs zero unreviewed price/policy items. | browser QA (`onboarding.mjs`, `golive.mjs`) |
| B4 | Stale copy: "PDF needs text reading, which this server doesn't have yet" | Written before `pypdf` was added. | Now: "PDF: text only, up to 10 pages and 2 MB." | browser QA |
| B5 | Lint error in the new intro banner (unescaped apostrophe) | My 2C code. | Escaped. | `eslint` |

## 3. Open items (not fixed)

- **O1. Root cause of the scheduler `MissingGreenlet` error is not confirmed.** It is raised from the payment-link poll path (`payment_links.poll_open_links` → `refresh`), which is pre-existing Phase 0/1 code. B1 stops it from blocking other jobs, but the error still logs each tick. Needs a focused look at the sync call inside the poll.
- **O2. A campaign waiting on its template does not resume by itself.** When Meta approves the template later, the owner must press "Apply everything" again. Product should decide whether the scheduler should resume these automatically.
- **O3. Template limit has no value.** No plan defines `max_templates`, so the "Won't fit" rule never fires. Product needs to set the number per plan. I did not invent one.
- **O4. The "AI calls" counter on the page did not move after a failed "Tell the AI what to change".** Browser QA showed "AI calls: 0 of 6" after the error message. Not investigated: whether a failed call should count against the cap.
- **O5. When the AI call fails, FAQ drafts are created with empty answers.** The owner sees empty "Needs review" cards. Clear, but not helpful. Product decision.
- **O6. Free plan gated pages still send API requests** that return 402 (4 console errors per visit to a gated route). Low severity; the upgrade prompt still shows.
- **O7. Not covered by browser QA:** the public pricing page; ROI page figures; Owner briefing opt-in form interactions (only the lock is checked); campaign reports; the embedded WhatsApp signup redirect (needs Meta's real signup flow, so covered by code only).
- **O8. One `SAWarning: fully NULL primary key identity`** shows in the test run for `test_one_scheduler_tick_advances_a_run_to_ready`. I did not trace which query causes it.
- **O9. Push is blocked.** `git push` to `BuildStack-AILFG/wap.git` returns 403 for the account in use. Needs repository write access. No credentials were changed.
- **O10. Real Meta, Razorpay and AI providers were not called.** All were replaced by local mocks (see section 5). Real-provider behaviour is untested.

## 4. Test results

- Backend full suite, three runs in a row: **332 passed** each time (157.8 s, 149.6 s, 142.9 s). One SAWarning (O8).
- Focused 2B/2C onboarding tests: 50 passed (`test_phase2c_part1.py`, `test_phase2b_onboarding.py`, `test_phase2b_part0.py`).
- `npx tsc --noEmit` (frontend): exit 0.
- `npx eslint` on the changed frontend files: exit 0.
- Migration head: **`0013` (single head)**, on both the test database and `wa_qa`.

## 5. QA environment and method

- Database: `wa_qa` in its own container `wa-qa-db`, host port **55433**. The dev database (`whatsapp-automation-db`, port 5432) and any remote database were never connected to. `seed_qa.py` refuses any URL except `localhost:55433/wa_qa`.
- Backend: `uvicorn app.main:app --port 8000`, started with `DATABASE_URL` set to `wa_qa`, `GRAPH_API_BASE` and `ANTHROPIC_API_BASE` set to the local mock (`qa/fake_meta.py`, `127.0.0.1:8099`), and a placeholder `ANTHROPIC_API_KEY`.
- Meta, AI, and payment calls: Meta and the AI provider go to the local mock, which logs every call (`qa/fake_meta.log`). Razorpay is not called: the seeded unpaid links are older than the 14-day poll window.
- Frontend: the existing dev server on port 3000 (uses `NEXT_PUBLIC_API_URL=http://localhost:8000/api`).
- Browser: Playwright (`playwright-core`, dev-only, in `qa/`, not shipped) driving the installed Google Chrome. No browser download.
- Five workspaces, one per plan, each with an owner login (`qa-<plan>@qa.example.com`). The password is the QA-only value in `seed_qa.py`.
- Seed data: contacts (3 opted in, 1 opted out, 2 with no consent), conversations with AI replies, imported-history messages, deals, paid and unpaid payment links, a completed broadcast with delivery stats, an approved and a rejected template.

### Screenshots

Under `docs/qa/phase2c/<plan>/`. Pages: `01`–`12` (login, pages), `30`–`38` (core flows, AI actions); Pro and Premium also `10`–`20` (onboarding and go-live).

## 6. Checklist: pages by plan

PASS means the page access matches the plan. Pro-only pages (ROI, owner briefing, AI actions, onboarding) must be locked on Free, Starter and Growth and open on Pro and Premium.

| Page | free | starter | growth | pro | premium | Screenshot (per plan) |
|---|---|---|---|---|---|---|
| dashboard | PASS open | PASS open | PASS open | PASS open | PASS open | `docs/qa/phase2c/<plan>/02-dashboard.png` |
| inbox | PASS open | PASS open | PASS open | PASS open | PASS open | `docs/qa/phase2c/<plan>/03-inbox.png` |
| contacts | PASS open | PASS open | PASS open | PASS open | PASS open | `docs/qa/phase2c/<plan>/04-contacts.png` |
| broadcasts | PASS open | PASS open | PASS open | PASS open | PASS open | `docs/qa/phase2c/<plan>/05-broadcasts.png` |
| templates | PASS open | PASS open | PASS open | PASS open | PASS open | `docs/qa/phase2c/<plan>/06-templates.png` |
| flow-builder | PASS open | PASS open | PASS open | PASS open | PASS open | `docs/qa/phase2c/<plan>/07-flow-builder.png` |
| roi | PASS locked | PASS locked | PASS locked | PASS open | PASS open | `docs/qa/phase2c/<plan>/08-roi.png` |
| settings-briefing | PASS locked | PASS locked | PASS locked | PASS open | PASS open | `docs/qa/phase2c/<plan>/09-settings-briefing.png` |
| ai-actions | PASS locked | PASS locked | PASS locked | PASS open | PASS open | `docs/qa/phase2c/<plan>/10-ai-actions.png` |
| onboarding | PASS locked | PASS locked | PASS locked | PASS open | PASS open | `docs/qa/phase2c/<plan>/11-onboarding.png` |
| whatsapp | PASS open | PASS open | PASS open | PASS open | PASS open | `docs/qa/phase2c/<plan>/12-whatsapp.png` |

### 6a. Onboarding, dashboard card and intro (Pro, Premium)

| Plan | Check | Result | Evidence |
|---|---|---|---|
| pro | home shows 'Set up with AI' card before any run is applied | PASS |  |
| pro | dismissing the card hides it on the spot | PASS |  |
| pro | dismissal survives a reload | PASS |  |
| pro | onboarding shows intro banner when opened with ?intro=1 | PASS |  |
| pro | start setup creates a run | PASS | Status: readyProgress: |
| pro | background drafting reaches ready or failed (not stuck) | PASS | status=ready |
| pro | unreviewed price/policy blocks 'Apply everything' | PASS | gateShown=true |
| pro | 'Turn on AI agent only' is available as the partial go-live | PASS |  |
| pro | turning a card off marks it Off | PASS |  |
| pro | turning it back on restores it | PASS |  |
| pro | 'Tell the AI what to change' gives an answer or a clear error (no silent change) | PASS |  |
| premium | home shows 'Set up with AI' card before any run is applied | PASS |  |
| premium | dismissing the card hides it on the spot | PASS |  |
| premium | dismissal survives a reload | PASS |  |
| premium | onboarding shows intro banner when opened with ?intro=1 | PASS |  |
| premium | start setup creates a run | PASS | Status: readyProgress: |
| premium | background drafting reaches ready or failed (not stuck) | PASS | status=ready |
| premium | unreviewed price/policy blocks 'Apply everything' | PASS | gateShown=true |
| premium | 'Turn on AI agent only' is available as the partial go-live | PASS |  |
| premium | turning a card off marks it Off | PASS |  |
| premium | turning it back on restores it | PASS |  |
| premium | 'Tell the AI what to change' gives an answer or a clear error (no silent change) | PASS |  |

### 6b. Go-live (Pro AI-only; Premium Apply everything)

| Plan | Check | Result | Evidence |
|---|---|---|---|
| pro | run is ready before go-live | PASS | status=ready |
| pro | AI-only go-live completes | PASS | Applied: 1 |
| pro | home 'Set up with AI' card hidden after go-live | PASS |  |
| premium | price and policy fields accept a review (fields not yet applied are editable) | PASS | filled=2 |
| premium | run is ready before go-live | PASS | status=ready |
| premium | Apply everything completes after review | PASS | Applied: 8 |
| premium | summary says how many FAQs were left as drafts | PASS | 4 FAQs left for review |
| premium | first campaign is created as pending approval (or waits on its template) | PASS |  |
| premium | home 'Set up with AI' card hidden after go-live | PASS |  |

### 6c. Core flows and AI actions (all plans)

| Plan | Check | Result | Evidence |
|---|---|---|---|
| free | login succeeds | PASS |  |
| free | plan name shown in Plan & billing | PASS |  |
| free | contacts list shows QA customers | PASS |  |
| free | inbox lists seeded conversation | PASS |  |
| free | inbox: send a reply | PASS |  |
| free | broadcast list shows seeded campaign with delivery stats | PASS |  |
| free | templates list shows approved and rejected | PASS |  |
| free | template create (draft saved) | PASS |  |
| free | flow create opens the editor | PASS | /dashboard/flow-builder/84ad7473-5a4f-4498-9fb1-9a7541467842 |
| free | AI actions locked on this plan | PASS |  |
| starter | login succeeds | PASS |  |
| starter | plan name shown in Plan & billing | PASS |  |
| starter | contacts list shows QA customers | PASS |  |
| starter | inbox lists seeded conversation | PASS |  |
| starter | inbox: send a reply | PASS |  |
| starter | broadcast list shows seeded campaign with delivery stats | PASS |  |
| starter | templates list shows approved and rejected | PASS |  |
| starter | template create (draft saved) | PASS |  |
| starter | flow create opens the editor | PASS | /dashboard/flow-builder/9b3937d8-cf63-41d1-ba51-d04d0d0c283f |
| starter | AI actions locked on this plan | PASS |  |
| growth | login succeeds | PASS |  |
| growth | plan name shown in Plan & billing | PASS |  |
| growth | contacts list shows QA customers | PASS |  |
| growth | inbox lists seeded conversation | PASS |  |
| growth | inbox: send a reply | PASS |  |
| growth | broadcast list shows seeded campaign with delivery stats | PASS |  |
| growth | templates list shows approved and rejected | PASS |  |
| growth | template create (draft saved) | PASS |  |
| growth | flow create opens the editor | PASS | /dashboard/flow-builder/826106e4-fcd0-415f-b342-b741232bb6f6 |
| growth | AI actions locked on this plan | PASS |  |
| pro | login succeeds | PASS |  |
| pro | plan name shown in Plan & billing | PASS |  |
| pro | contacts list shows QA customers | PASS |  |
| pro | inbox lists seeded conversation | PASS |  |
| pro | inbox: send a reply | PASS |  |
| pro | broadcast list shows seeded campaign with delivery stats | PASS |  |
| pro | templates list shows approved and rejected | PASS |  |
| pro | template create (draft saved) | PASS |  |
| pro | flow create opens the editor | PASS | /dashboard/flow-builder/b8e821ec-2ed7-44b7-a020-9012876dcbc7 |
| pro | AI actions page opens | PASS |  |
| pro | draft with AI saves a template draft (not submitted) | PASS |  |
| pro | approvals list is empty when nothing was applied for approval | PASS |  |
| premium | login succeeds | PASS |  |
| premium | plan name shown in Plan & billing | PASS |  |
| premium | contacts list shows QA customers | PASS |  |
| premium | inbox lists seeded conversation | PASS |  |
| premium | inbox: send a reply | PASS |  |
| premium | broadcast list shows seeded campaign with delivery stats | PASS |  |
| premium | templates list shows approved and rejected | PASS |  |
| premium | template create (draft saved) | PASS |  |
| premium | flow create opens the editor | PASS | /dashboard/flow-builder/d510da81-bf1c-4dbb-896c-2828a8693e83 |
| premium | AI actions page opens | PASS |  |
| premium | draft with AI saves a template draft (not submitted) | PASS |  |
| premium | approval can be rejected | PASS |  |

Result files: `docs/qa/phase2c/walkthrough-results.json`, `onboarding-checks.json`, `golive-checks.json`, `flows-checks.json`.

## 7. Bugs seen during the run that are environment-only

- The scheduler's hourly account refresh called Meta's live Graph API with the placeholder token, which marked all five accounts as `error`. Fixed for QA by pointing `GRAPH_API_BASE` at the local mock. Product note: a QA-like placeholder account will keep calling live Meta unless it is set up differently.
- The payment-link poller would call Razorpay for seeded links. Fixed for QA by aging the seeded unpaid links past the poll window.

## 8. Recreate and delete the QA environment

Recreate (PowerShell, from `C:\talkforgrow\wap`):

```powershell
docker run -d --name wa-qa-db -e POSTGRES_PASSWORD=postgres -p 55433:5432 postgres:16
docker exec wa-qa-db psql -U postgres -c "CREATE DATABASE wa_qa;"
```

```powershell
cd backend
$env:DATABASE_URL="postgresql://postgres:postgres@localhost:55433/wa_qa"; $env:DATABASE_URL_SYNC="postgresql+psycopg://postgres:postgres@localhost:55433/wa_qa"
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe scripts\seed_plans.py
.venv\Scripts\python.exe scripts\seed_qa.py
```

Start the mocks and the backend, then the frontend and the walkthrough:

```powershell
cd ..\qa; ..\backend\.venv\Scripts\python.exe fake_meta.py
```

```powershell
cd ..\backend; $env:GRAPH_API_BASE="http://127.0.0.1:8099"; $env:ANTHROPIC_API_BASE="http://127.0.0.1:8099"; $env:ANTHROPIC_API_KEY="qa-mock-key-not-real"; .venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

```powershell
cd ..\frontend; npm run dev
```

```powershell
cd ..\qa; node walkthrough.mjs; node onboarding.mjs; node golive.mjs; node flows.mjs
```

Delete (stops only what this QA run started; the frontend dev server may be shared, so stop it by its own PID):

```powershell
docker rm -f wa-qa-db
Remove-Item -Recurse -Force C:\talkforgrow\wap\docs\qa\phase2c
```

Stop the backend and the fake Meta server by PID (find each with `netstat -ano | findstr :8000` and `:8099`).

## 9. Commit and git state

Commit on `feature/pro-phase2c` only. No push, no merge to `main`. Lock files (`frontend/package-lock.json`, the root `package-lock.json`) are not staged. The `qa/` folder has its own `package.json`, and its `node_modules/` is git-ignored.
