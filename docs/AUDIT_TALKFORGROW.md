# TalkForGrow — Codebase Audit

Read-only audit of `C:\talkforgrow\wap` (branch `main`). No source, config, migration or dependency was changed, and nothing was run against a database or external API. Every statement cites the file it came from. "Not found" means the search did not find it; "Unclear" means the code is ambiguous.

---

## 1. Overview

### Stack

| Layer | Technology | Where |
|---|---|---|
| Frontend | Next.js 16.3.5 (app router), React 19.2.8, Tailwind v4, lucide-react, framer-motion (in `package.json`, not imported by landing code) | `frontend/package.json` |
| Backend | FastAPI 0.115.6, Uvicorn, Pydantic 2 | `backend/requirements.txt` |
| Database | PostgreSQL via `asyncpg` (app) and `psycopg` (sync/alembic) | `backend/requirements.txt`, `backend/app/core/config.py` (`database_url`, `database_url_sync`) |
| ORM / migrations | SQLAlchemy 2.0 async, Alembic 1.14 (11 files in `backend/alembic/versions/`) | `backend/app/db/`, `backend/alembic/` |
| Background jobs | No external queue. In-process `asyncio` tasks plus a polling loop; leader election via a Postgres advisory lock | `backend/app/services/scheduler.py` (`_loop`, `_acquire_leader`, `pg_try_advisory_lock`), `backend/app/services/broadcasts.py` (`start_in_background`) |
| Cache | None. Rate limiting is in memory per process | `backend/app/core/ratelimit.py` (its docstring says swap for Redis when scaling out) |
| Auth | JWT access + refresh tokens (bcrypt passwords, hashed refresh tokens), Google OAuth | `backend/app/core/security.py`, `backend/app/api/auth.py` |
| Encryption at rest | Fernet/AES helper for stored keys and tokens | `backend/app/core/crypto.py` |
| Hosting config | Backend: Dockerfile + Railway (`healthcheckPath=/api/health`, restart on failure). Frontend: **Not found** (no `vercel.json`, no Cloudflare config) | `backend/Dockerfile`, `backend/railway.toml` |

### Folder layout

```
wap/
  package.json              # root: `npm run dev` starts Postgres + backend + frontend (scripts/dev.mjs), `npm run kill`
  backend/
    app/
      main.py               # FastAPI app, lifespan starts the scheduler
      api/                  # ~28 routers (auth, whatsapp, webhooks, broadcasts, templates, ai, billing, admin, ...)
      services/             # business logic (whatsapp/, ai/, automation/, billing, broadcasts, scheduler, ...)
      models/               # SQLAlchemy models (one file per area)
      core/                 # config, security, crypto, ratelimit, password policy
      db/                   # engine/session, Base
    alembic/                # migrations
    tests/                  # 14 test_*.py files
    scripts/seed_plans.py
    railway.toml, Dockerfile, requirements*.txt
  frontend/
    src/app/                # routes: (site) marketing pages, dashboard/, admin, login, ...
    src/components/         # landing/, dashboard/, admin/, sales/, site/
    src/lib/                # api client, site config, marketing tokens, plans fallback
    public/images/site/     # landing photos
```

Workers are not separate processes. The scheduler runs inside the API process (`backend/app/main.py` lifespan calls `scheduler.start()`), and broadcasts run as `asyncio` tasks in the same process.

### Running locally (from `package.json`, `README.md`, and the root script, not executed)

- Root: `npm run dev` runs `scripts/dev.mjs`, which starts Postgres, the backend and the frontend together. `npm run kill` stops them.
- Backend and frontend can also be started on their own (see `backend/README.md` and `frontend/README.md`). Environment variables are named in `backend/app/core/config.py`; `frontend/.env.example` sets `NEXT_PUBLIC_API_URL`.

---

## 2. Plans, billing and entitlements

### Where plans are defined

| Source | What it holds |
|---|---|
| `backend/app/services/plan_catalog.py` | Seed catalogue: prices (paise per month, quarterly, yearly), quotas, feature switches for Free, Trial, Starter, Growth, Scale (hidden), Enterprise |
| `backend/app/models/plan.py` | `plans` table: `id` (text slug), `name`, `price_*`, `quotas` (JSON), `features` (JSON), `is_public`, `is_default_trial` |
| `backend/scripts/seed_plans.py` | Inserts missing plans only. Existing rows are not overwritten |
| Migration 0004 (per the `plan_catalog.py` docstring) | Moves existing DBs onto the catalogue once. **Not verified** (not opened) |
| `frontend/src/lib/site/plans.ts` | Fallback copy of prices for the marketing site |
| Razorpay | **Not found** as a plan or subscription object. Billing uses one-time Razorpay **orders** per period (`backend/app/services/billing.py`, `create_order`), not Razorpay Subscriptions or plan IDs |

Prices (from `plan_catalog.py`, paise/month): Starter 79900, Growth 129900, Scale 599900 (hidden), Enterprise custom.

### Limits per plan and where each one is enforced

Quotas are read by `backend/app/services/quotas.py` (`quotas_for`, `enforce`). A missing or negative limit means unlimited. A workspace can also override quotas (`tenant.quotas_override`).

| Quota key | Starter | Growth | Enforced in (backend) |
|---|---|---|---|
| `max_whatsapp_numbers` | 1 | 3 | `api/whatsapp.py:103, 121` |
| `max_team_members` | 3 | 8 | `api/team.py:121` |
| `max_automation_flows` | 5 | 20 | `api/flows.py:83, 140` |
| `max_contacts` | 2,000 | 10,000 | `api/contacts.py:144`, `api/public.py:112`, `api/public_api.py:90, 137`, `services/lead_sources.py:85` |
| `max_broadcast_recipients_per_month` | 2,000 | 10,000 | `api/broadcasts.py:117` (uses `broadcasts.monthly_recipient_count`) |
| `ai_replies_included_per_month` | 500 | 2,000 | `services/ai/agent.py` `_meter` (platform key only) |
| `max_knowledge_sources` | 3 | 10 | `api/ai.py:119` |

Free and Trial limits are in the same file (`plan_catalog.py`): Free allows 1 number, 1 member, 200 contacts, 20 recipients/month and 0 AI replies. Trial allows 3 members, 1,000 contacts, 200 AI replies and 2 knowledge sources.

Feature switches (`plan_catalog.FEATURES`) and where each is checked:

| Feature | Gate | Location |
|---|---|---|
| `conversation_analytics` | `require_feature` | `api/analytics.py:36` |
| `sales_reports` | `require_feature` | `api/pipeline.py:188` |
| `api_access` | `require_feature` on router, `ensure_feature` in public API | `api/developer.py:22`, `api/public_api.py:43` |
| `integrations` | `require_feature` on router | `api/integrations.py:26` |
| `assignment_rules` | `ensure_feature` | `api/settings.py:196` |
| `campaign_reports` | **Not found** as a server check | — |
| `ai_agent` | **Not found** as a server check (see gap below) | — |

**Important gap:** `ai_agent` is set to `false` on Free in `plan_catalog.py` (`_FREE_FEATURES`), but no backend code calls `ensure_feature` or `require_feature` with `"ai_agent"`. `ai/agent.py` `get_config` only reads `tenant.settings["ai"]["enabled"]`. A Free workspace with its own AI key can run the agent. Quotas do not stop it either, because the quota check runs only when the platform key is used (see `_meter`).

### Billing, trial, grace, upgrade and credit

- **Trial:** 14 days by default (`entitlements.TRIAL_DAYS_DEFAULT`), editable as platform setting `trial_days`. `tenant.trial_ends_at` (`models/tenant.py`).
- **Grace:** 2 days after a paid plan expires (`services/billing.py` line 35, `GRACE = timedelta(days=2)`). Reminder 7 days before expiry (`REMIND_BEFORE`).
- **Lapse:** `billing.housekeeping()` (line 314) moves lapsed trials and paid plans to `free`. It runs every 30 minutes from the scheduler (`services/scheduler.py`, `_billing_housekeeping`).
- **Upgrade credit:** `billing.quote()` credits the unused value of the current plan against the new one (`_unused_value`, line 174), with a minimum charge (`MIN_CHARGE`).
- **Tax:** GST at `gst_percent` (18), with GST invoice numbers (`_next_invoice`, line 228).
- **Downgrade:** Not found as a separate flow. A paid plan simply lapses to Free.

### Feature flags or entitlement system

There is a feature-switch system (`features` JSON on `plans`, `entitlements.features_of`), but it covers only the gates listed above. The UI reads it from `/api/auth` and `/api/public/plans` (`api/auth.py:220`, `api/public.py:56`) and admin reads it in `api/admin.py`.

### Every place a new tier would need to be touched

1. `backend/app/services/plan_catalog.py`: add the plan to `PLANS` with prices, `quotas` and `features`. Add any new feature key to `FEATURES`.
2. `backend/app/models/plan.py` comment and `backend/scripts/seed_plans.py`: the seed for new DBs. Production rows are added through the admin console (`api/admin.py`, `components/admin/AdminPlans.tsx`).
3. `backend/app/services/billing.py`: `per_month_price` and `is_purchasable` use the plan row, so no code change is needed for a new paid plan, but `UNPAID_PLANS` (line 37) and `housekeeping` (line 321) hard-code `free`, `trial`, `enterprise`. Any new plan that is paid must be **not** in that list. Check this.
4. `backend/app/api/billing.py`: plan selection and `create_order` validation.
5. `frontend/src/lib/site/plans.ts` and `frontend/src/components/landing/HomePricingSection.tsx`, `frontend/src/app/(site)/pricing/page.tsx`: public pricing copy.
6. `frontend/src/components/dashboard/UpgradeGate.tsx`, `TopBar.tsx`, `dashboard/settings/page.tsx`, `components/sales/BillingTab.tsx`: upgrade prompts and plan display.
7. Tests in `backend/tests/test_plans_admin.py` and `test_billing_pipeline.py`.

---

## 3. Data model

Tables (from `__tablename__` in `backend/app/models/`):

| Area | Tables | Key fields and relations |
|---|---|---|
| Tenancy and users | `tenants`, `users`, `tenant_memberships`, `refresh_tokens`, `team_invites` | `tenants`: `plan_id` (FK `plans.id`), `quotas_override`, `trial_ends_at`, `plan_expires_at`, `settings` JSON, `status`. `users`: `email` unique, `password_hash`, `auth_provider`. `tenant_memberships`: `tenant_id`, `user_id`, `role` (owner/admin/agent/viewer), `assistant_enabled`, `assistant_state` |
| Plans and billing | `plans`, `payments`, `payment_links`, `platform_settings` | `payments`: `tenant_id`, `plan_id`, `interval`, `base_amount`, `credit_amount`, `gst_amount`, `total_amount`, `razorpay_order_id` (unique), `invoice_number` (unique), `period_start/end`, `profile_snapshot`. `payment_links`: `tenant_id`, `contact_id`, `deal_id`, `razorpay_link_id`, `amount`, `status` |
| WhatsApp | `whatsapp_accounts`, `whatsapp_templates`, `webhook_ingress` | Per-account `webhook_key`, `verify_token`, `phone_number_id`, `quality_rating`, `status`. Templates: `meta_rejection_reason` (per `api/analytics.py:113`) |
| Contacts and inbox | `contacts`, `contact_events`, `conversations`, `messages`, `custom_replies` | Contact `custom_fields` JSON, `tags`. Conversations hold the 24h window timestamps. Messages store raw payloads |
| Broadcasts | `broadcasts`, `broadcast_recipients`, `segments` | Recipient `status` drives the send loop (`services/broadcasts.py` `_send_loop`) |
| Automation | `automation_flows`, `automation_executions`, `followup_sequences`, `followup_enrollments` | Flow execution log in `automation_executions` |
| AI | `knowledge_sources`, `knowledge_chunks` | Full-text search, no embeddings. AI config and usage counter live in `tenants.settings["ai"]` and `tenants.settings["ai_usage"]` (JSON, not a table) |
| Sales | `pipeline_stages`, `deals`, `deal_activities`, `sales_tasks` | `deals` linked to contacts. Payment links can reference `deal_id` |
| Commerce | `products`, `commerce_orders`, `commerce_settings` | Catalog and orders over WhatsApp |
| Integrations and API | `integrations`, `api_keys`, `outbound_webhooks`, `widgets`, `public_forms`, `newsletter_subscribers`, `contact_messages` | Integration credentials are encrypted (`credentials_enc`) |
| Audit | No general audit table. `automation_executions` is the only log of actions; **Not found** for user actions | — |

Relations: nearly every table has `tenant_id` (FK to `tenants`, most with `ondelete=CASCADE`).

### Multi-tenancy

- The tenant comes from the JWT claim `tenant_id` (`backend/app/api/deps.py` `get_current_tenant_id`, line 48). Queries filter by `tenant_id` (checked in `api/billing.py:243`, `api/pipeline.py`, `api/analytics.py`).
- Webhooks resolve the tenant from the WhatsApp account row (`webhook_key` or `phone_number_id`), not from a token (`api/webhooks.py`, `services/whatsapp/inbound.py` `_account_for_phone`).
- Row-level security in Postgres: **Not found**. Isolation depends entirely on application queries.

---

## 4. WhatsApp integration

### Embedded Signup and manual connect

- Config and launch: `meta_config_id` (`core/config.py` line 48) is passed to the frontend for Embedded Signup. Frontend launch code: **Unclear**, not opened in this pass.
- Token exchange and storage: `backend/app/services/whatsapp/accounts.py`. Tokens are stored encrypted (`whatsapp_account.py`, `crypto.py`).
- Onboarding after connect: contacts (`smb_app_state_sync`) and chat history (`history`) are requested once, in that order (`accounts.py` line 149). Comment says a failure there cannot be retried without re-onboarding.
- Manual "use my own WABA credentials" connect: the route is in `api/whatsapp.py`. Full path **Unclear**.
- Meta callbacks: `api/meta_callbacks.py` verifies `signed_request` with HMAC-SHA256 (line 45) for deauthorize and data-deletion.

### Webhooks

Routes (`backend/app/api/webhooks.py`):

- `GET /webhooks/whatsapp` and `GET /webhooks/whatsapp/{key}`: Meta verification challenge. Token compared with `hmac.compare_digest`.
- `POST /webhooks/whatsapp` (platform URL) and `POST /webhooks/whatsapp/{key}` (per-account URL).
- Signature: `_receive` reads the raw body, checks the 256 KB limit, and calls `inbound.verify_signature` (`services/whatsapp/inbound.py` line 46). The secret comes from the account, or from the platform secret when no account is given (`app_secret_for`). Missing secret fails closed (401).
- Routing: `inbound.ingest` (line 120) and `_account_for_phone` / `_account_for_waba` (lines 153, 157). Account is resolved from `phone_number_id`, then WABA id as a fallback.

Fields handled (`inbound.ingest`, lines 128–146):

| Field | Handler | Status |
|---|---|---|
| `messages` | `_handle_messages_change` → `_handle_inbound_message` | Implemented |
| statuses (inside `messages`) | `_handle_status` (line 275) | Implemented; updates broadcast counts |
| `message_template_status_update` | `_handle_template_status` (line 339) | Implemented |
| `phone_number_quality_update` | `_handle_quality` (line 362) | Implemented |
| `account_update`, `account_review_update`, `template_category_update` | `_handle_notice` | Implemented |
| `smb_message_echoes` | `_handle_app_echoes` (line 414) | Implemented (coexistence) |
| `history` | `_handle_app_history` (line 430) | Implemented (coexistence) |
| `smb_app_state_sync` | `_handle_app_contacts` (line 460) | Implemented (coexistence) |
| Anything else | counted as `other` | Ignored |

Each change is wrapped in try/except. A failing change is logged and rolled back, and the rest of the batch continues (line 147–150).

Coexistence status: **implemented** for echoes, history and contacts, with a "history declined" notice path (`ingest` line 123). Whether the `featureType` value is sent in the Embedded Signup launch is **Unclear**.

### Sending

- Service: `backend/app/services/whatsapp/messaging.py` `send_message` (line 98). Types: text, media, interactive (buttons and lists, lines 180–200), template, catalog (`api/commerce.py`).
- 24-hour window: `window_open` (line 39) and `window_expires_at` (line 46). Non-template sends outside the window are refused locally with code `outside_window` (line 128–130). Opt-out refusal exists (`WA`-side error class, line 27).
- Graph calls: `services/whatsapp/graph.py` (263 lines). Errors carry `is_rate_limited` and `is_auth` (used by broadcasts).
- Retries for a single send: **Not found** in `messaging.py`. Broadcasts retry failed recipients only when a user calls `retry_failed` (`broadcasts.py` line 293).
- Throttling: a fixed delay between sends in broadcasts (`broadcast_send_delay_ms`, default 60 ms) and `BATCH = 25`. No per-number token bucket for live inbox replies: **Not found**.

### Templates

- `services/whatsapp/templates.py`: validation (`validate_template`, line 40), build of Meta components (line 107), parsing of Meta components (line 151), `submit_template` (line 253), `sync_templates` (line 289), `delete_template_remote` (line 342).
- API (`api/templates.py`): list and library, create, update, submit, duplicate, delete, and `ai-draft` (line 210, uses `ai_agent.complete`).
- Rejections: the reason is stored in `meta_rejection_reason` (`api/analytics.py:113` reads it for notifications). Automatic fix and resubmit: **Not found**.

### Broadcasts

- Audience (`broadcasts.resolve_audience`, line 50): by tag, segment, or uploaded rows. All matching contacts are loaded into memory (`scalars()`, line 71). Opt-in check: **Unclear**, not seen in `resolve_audience`.
- Scheduling: `status` `draft` / `scheduled` / `sending`. `_claim` (line 162) claims a broadcast atomically with `UPDATE … RETURNING`, so only one worker sends it.
- Send loop (`_send_loop`, line 191): batches of 25 with `FOR UPDATE SKIP LOCKED`, commits each recipient's outcome, stops after `MAX_CONSECUTIVE_FAILURES`, pauses on rate limit, RED quality rating, or auth error.
- Delivery and read tracking: from status webhooks (`_handle_status`) and `recount_broadcast` (line 324).
- Cost tracking: **Not found** (no per-message cost field).

---

## 5. AI features

### Agent

- Module: `backend/app/services/ai/agent.py`. Providers: Anthropic, OpenAI, xAI, Groq, Vercel AI Gateway (`complete`, line ~185 onward). Config from `core/config.py` (`anthropic_api_key`, `ai_gateway_api_key`, etc.).
- BYOK: a workspace key is stored encrypted in `tenants.settings["ai"]["api_key_enc"]`. `connection()` (line 129) uses it first, and the platform key is the fallback.
- Prompt: `build_system_prompt` (line 256). Persona, business name, tone, language, custom instructions, qualification fields for `leads` agents, and knowledge chunks.
- Knowledge: `services/ai/knowledge.py`. Chunked at about 900 characters, retrieved with Postgres full-text search. **No embeddings or vector store.**
- Tool or function calling: **Not found**. The model returns JSON (`reply`, `options`, `handoff`, `confidence`), parsed by `_parse_json`.
- Conversation memory: last messages from the conversation (`_history`).
- Handoff: explicit keywords (`wants_human`, line 291) or model-set `handoff=true` (line 275–276).
- AI pause: **Unclear**. Handoff is recorded in the result, but I did not find the code that stops the agent after handoff in this pass.
- Usage counting: `_meter` (line ~150) increments `tenants.settings["ai_usage"]` per month. This is a read-modify-write of a JSON field, so concurrent replies can lose increments.
- Plan limit: `ai_replies_included_per_month` is enforced only when the platform key is used. BYOK calls are never blocked by the quota.

### Off-topic guardrail

The prompt tells the model to ground facts in the knowledge base and to hand off when the knowledge does not cover a question (line 274–275). There is no explicit off-topic refusal rule or classifier. Guardrails are prompt-only.

### Other AI uses

Follow-up drafts (`services/followups.py` line 178), lead scoring (`services/lead_scoring.py`), template drafts (`api/templates.py` line 215), team-hub assistant (`services/team_hub.py` line 356), and automation intent matching (`services/automation/dispatcher.py` line 251).

---

## 6. Payments and revenue tracking

### TalkForGrow subscriptions (Razorpay orders)

- `services/razorpay.py`: REST client and signature helpers. `verify_payment_signature` (line 93) checks the checkout callback. `verify_webhook_signature` (line 101) checks the webhook body with HMAC-SHA256.
- `api/billing.py`: order creation, the checkout callback (line 150, signature verified), and `POST /billing/webhook` (line 180–189, signature verified, secret from `razorpay_webhook_secret`, fails closed with 503 if unset).
- Activation: `services/billing.py` `activate` (line 235) marks the payment paid and sets the plan period. Idempotent through the unique `razorpay_payment_id`.

### Customers' payment links (sent over WhatsApp)

- `services/payment_links.py`: create (`create_link`, line 99), mark paid (`mark_paid`, line 130), webhook handler (`handle_webhook_event`, line 211).
- Webhook path: an integration's URL (`api/integrations.py` line 178–197) verifies the signature through the integration registry (`reg.verify`), then passes `payment_link.paid` events to `handle_webhook_event`. Matching is by tenant and `razorpay_link_id`.
- `PaymentLink` stores `contact_id` and `deal_id`. **There is no `conversation_id`, `campaign_id`, `broadcast_id` or `automation_id` column.**

### Revenue attribution today

| Question | Answer |
|---|---|
| Paid link → contact? | Yes (`contact_id`) |
| Paid link → deal? | Yes (`deal_id`) |
| Paid link → conversation or message? | **Not stored.** Only derivable if the link was sent from a conversation, which is not recorded |
| Paid link → broadcast or automation that sent it? | **Not stored** |
| Orders from commerce → conversation? | `commerce_orders` exists (`models/commerce.py`). Linkage **Unclear** |
| Revenue report | `api/pipeline.py` `report` (line 187, gated by `sales_reports`) reports on deals. Whether it sums paid payment links is **Unclear** |

---

## 7. Analytics and reporting

- Overview: `GET /analytics/overview` (`api/analytics.py` line 36, gated by `conversation_analytics`). Notifications: `GET /analytics/notifications` (line 97).
- Pipeline: `GET /pipeline/board`, `/deals`, `/deals/{id}`, `/report` (gated by `sales_reports`), `/export.csv` (`api/pipeline.py`).
- Campaign reports: data comes from `broadcasts` counts and status webhooks. The `campaign_reports` feature gate is **not enforced** on the server (see section 2).
- Scheduled jobs (`services/scheduler.py` `tick`, lines 45–70): broadcasts, flows, follow-ups, lead sources, delayed replies, WhatsApp account refresh, billing housekeeping (every 30 minutes), cleanup, and **daily team summaries** (`team_hub.send_daily_summaries`).
- Daily owner summary already exists (`services/team_hub.py`). The summary path can use email (`services/mailer.py` exists). Which channel is used for owner summaries, and whether it uses a WhatsApp template: **Unclear**, not traced in this pass.

---

## 8. Auth, roles and security

| Topic | Finding | Where |
|---|---|---|
| Passwords | bcrypt, 12 rounds | `core/security.py` line 26 |
| Password policy | Module exists | `core/password_policy.py` |
| Access token | JWT (`jose`), `access_token_expires_minutes` = 7 days | `core/config.py` line 34, `core/security.py` |
| Refresh token | Stored hashed (SHA-256), revocable, 30 days | `core/security.py` line 38, `models/refresh_token.py` |
| Google sign-in | Supported (`google_client_id`) | `api/auth.py` line 112 |
| Login rate limiting | Per IP (20/min) and per account (8/5 min) | `api/auth.py` lines 85–86 |
| Roles | owner, admin, agent, viewer | `models/tenant.py` line 65. Enforcement by role in routes: **Unclear**, not audited route by route |
| Platform admin | Email allowlist in settings (`platform_admin_emails`) | `api/deps.py` line 118–123 |
| Token encryption | Integration credentials and WhatsApp tokens encrypted (`core/crypto.py`) | `models/whatsapp_account.py`, `models/integration.py` |
| Secrets in code | None found in the files read. Secrets come from environment variables | `core/config.py` |
| Audit log | No general audit table (see section 3) | — |
| Security headers, CORS | CORS origin regex in config | `core/config.py` line 101 |

Risks:

- The admin allowlist is by email. Changing the list needs a deploy or env change.
- Rate limits are in memory, so they reset on restart and do not work across replicas.

---

## 9. Quality and health

### Tests

- 14 test files in `backend/tests/` with about 178 test functions: `test_automation`, `test_billing_pipeline`, `test_coexistence`, `test_commerce_runtime`, `test_commerce_sync`, `test_followups`, `test_lead_scoring`, `test_lead_sources`, `test_meta_callbacks`, `test_plans_admin`, `test_platform`, `test_team_hub`, `test_templates_broadcasts`, `test_whatsapp_connection`.
- Frontend tests: **Not found** (no test script in `frontend/package.json`; `lint` only).
- Coverage percentage: **Not measured**.
- Gaps: no tests for `ai_agent` feature gate, for quota enforcement across all routes, or for the AI usage counter under concurrency. I did not confirm coverage per file in this pass.

### TODO, FIXME, dead code

- No `TODO`, `FIXME`, `XXX` or `HACK` markers in `backend/app` (search over `*.py`).
- `frontend/src/components/landing/Reveal.tsx` is new (landing animation) and not related.
- Duplicated logic: `ensure_feature` and `require_feature` in `services/entitlements.py` do the same check. Harmless, but two paths.

### Risks

1. **`ai_agent` feature switch is not enforced on the server.** Free workspaces with their own AI key can use the agent (section 5).
2. **BYOK bypasses the included AI reply quota.** Intended in the code, but it means the "AI replies per month" limit is not a real cap for BYOK users.
3. **AI usage counter is a JSON field updated read-modify-write** (`agent._meter`). Concurrent replies can under-count.
4. **Rate limiter is in memory.** Fine for one instance, wrong for scale-out (`core/ratelimit.py` docstring says so).
5. **Broadcast audience is loaded fully into memory** (`broadcasts.resolve_audience` line 71). Large audiences (50k+) will use a lot of RAM.
6. **Broadcast and scheduler run inside the API process.** A deploy or crash mid-broadcast depends on the advisory lock and `_claim` to resume. Resume after restart is handled by `due_broadcasts` (`broadcasts.py` line 286), but not tested here.
7. **`housekeeping` hard-codes plan IDs** (`billing.py` line 321: `("free", "trial", "enterprise")`). A new paid tier with a different ID is safe, but any change to these IDs must update this list.
8. **Webhook body is read in full before the signature check** (`api/webhooks.py` `_receive`). The size limit protects against huge bodies.
9. **No row-level isolation in Postgres.** Every query must filter by `tenant_id`. One missed filter leaks data across tenants.
10. **Revenue attribution data is missing** (section 6). Hard to add later without a migration on `payment_links`.

### Performance

- Broadcast audience loaded into memory (above).
- Per-recipient commit in the send loop (`broadcasts.py` line 218). Safe, but slow on large sends.
- `resolve_audience` loops over rows in Python. Possible N+1 on contacts: **Unclear**, not profiled.
- Indexes: `payment_links.razorpay_link_id`, `reference_id`, `payments.tenant_id` and others use `index=True` (`models/billing.py`). Full index review **not done**.
- Knowledge search uses Postgres full-text search. Fine for small bases, but no GIN index was seen in the models (**Unclear**).

---

## 10. Readiness for the Pro / Premium features

Effort: S = under 1 week, M = 1–3 weeks, L = more than 3 weeks.

### a. Text and voice AI copilot (Hindi/English → plan → execute with confirmation)

- **Reuse:** AI provider layer (`services/ai/agent.py` `complete`), JSON parsing, speech is **Not found** (no STT code).
- **Missing:** tool-calling loop, confirmation state, voice input (STT), intent-to-action mapping, copilot conversation storage.
- **Files:** new `services/copilot/`, `api/copilot.py`, frontend dashboard component, `models/copilot.py`.
- **Risk to Starter/Growth:** low, if the route is gated by a new feature key.
- **Effort:** L.

### b. Internal tools API for the copilot (create campaign, segment, template, stats, AI settings, knowledge)

- **Reuse:** the service layer already exists: `broadcasts.py`, `segments.py`, `services/whatsapp/templates.py`, `api/ai.py`, `knowledge.py`.
- **Missing:** a single typed tool registry with schemas, permission checks per tool, audit logging.
- **Files:** `services/tools/` (new) wrapping the existing services; routes stay as they are.
- **Risk:** the same service functions must keep their current behaviour, so wrap, don't refactor.
- **Effort:** M.

### c. Template autopilot (AI writes, submits, reads rejection, fixes, resubmits)

- **Reuse:** `ai-draft` (`api/templates.py` line 210), `submit_template` and `sync_templates` (`services/whatsapp/templates.py`), `meta_rejection_reason` storage, template status webhooks (`_handle_template_status`).
- **Missing:** automatic loop on rejection, retry limits, approval step.
- **Files:** `services/whatsapp/templates.py`, `services/automation/` (a scheduled job), `api/templates.py`.
- **Risk:** Meta policy. Auto-resubmitting many templates can hurt the account's quality. Cap attempts per template.
- **Effort:** M.

### d. Revenue autopilot (payment reminders, lead follow-ups, win-back, renewal, review requests; opt-in and 24h window)

- **Reuse:** follow-up sequences (`services/followups.py`, `models/followup.py`), payment-link state (`payment_links.py`), the 24h window check (`messaging.py`), scheduler (`scheduler.py`).
- **Missing:** a link from a payment link to the conversation that sent it (not stored), opt-in field check (**Unclear** if it exists), template-based sends for outside the window.
- **Files:** `services/followups.py`, `services/payment_links.py`, `models/billing.py` (add `conversation_id`, `source` columns), migration, `services/scheduler.py`.
- **Risk:** adding columns to `payment_links` is additive, but reminder messages sent to Starter/Growth users would change their behaviour. Gate it.
- **Effort:** M–L.

### e. ROI and revenue dashboard (₹ attributed, hours saved, lead→booking→paid funnel)

- **Reuse:** `api/pipeline.py` report, `api/analytics.py` overview, `payment_links` (contact/deal), deal stages.
- **Missing:** attribution (see section 6), "hours saved" (no time tracking; would need an estimate model), booking data (no booking model found: **Not found**).
- **Files:** new `services/roi.py`, `api/analytics.py` (new route), frontend dashboard.
- **Effort:** M for funnel from existing data. L for true ₹ attribution, because it needs the schema change in (d).

### f. Daily owner briefing via WhatsApp template + approval

- **Reuse:** daily team summaries already exist (`services/team_hub.py` `send_daily_summaries`, scheduler line 69), and `team_hub.py` already has an AI-summary path.
- **Missing:** a utility-category template for the briefing, the approval step, and a per-owner opt-in.
- **Files:** `services/team_hub.py`, `services/templating.py`, template seed.
- **Effort:** S–M.

### g. Industry playbooks (one-click setup per industry)

- **Reuse:** flows (`services/automation/flow_engine.py`), templates library (`api/templates.py` `/library`), knowledge base, AI config (`api/ai.py`).
- **Missing:** playbook definitions (data), an apply endpoint that creates flows, templates and knowledge in one transaction.
- **Files:** `services/playbooks/` (new), `api/` new route.
- **Risk:** must respect quotas (`max_automation_flows`, `max_knowledge_sources`) via `quotas.enforce`.
- **Effort:** M.

### h. Outcome-based billing (per booking, or % of recovered revenue)

- **Reuse:** payment links and webhooks (`payment_links.handle_webhook_event`), Razorpay client, invoice code (`services/billing.py`).
- **Missing:** outcome events that are trustworthy (a booking model is **Not found**), metering table, recurring charge (Razorpay Subscriptions are not used, see section 2), GST for usage invoices.
- **Files:** new `models/usage.py`, `services/billing.py`, `services/razorpay.py`.
- **Risk:** billing logic changes touch every paying customer. Keep it behind a separate plan type and a separate invoice path.
- **Effort:** L.

---

## 11. Recommended plan-gating approach

### Proposal: entitlements table, enforced in middleware, mirrored in the frontend

The current model already has the right shape: `plans.features` and `plans.quotas` JSON, `features_of` for reads, `quotas.enforce` for writes. The gaps are that `ai_agent` is not enforced, and that new features need a `require_feature` on every route by hand.

Recommended steps:

1. **Add `ai_agent` enforcement** at the two entry points: `services/ai/agent.py` `get_config` callers in `services/automation/dispatcher.py` and `services/automation/flow_engine.py`, and `api/ai.py` writes. Use `ensure_feature` style check that returns "no AI" rather than raising inside the webhook path. This changes Free behaviour only, which is what the plan already says.
2. **Add new feature keys** in `plan_catalog.FEATURES`: for example `copilot`, `template_autopilot`, `revenue_autopilot`, `roi_dashboard`, `owner_briefing`, `playbooks`, `outcome_billing`. Set them to `False` on Starter, Growth, Free and Trial in `PLANS`. Set them to `True` on new `pro` and `premium` entries. A feature missing from a plan is ON (`entitlements.features_of` line 20–23), so **set the new keys explicitly to `False` on every existing plan**. This is the single most important step to keep Starter and Growth unchanged.
3. **Add a `require_feature` dependency** to each new router, using the existing helper (`services/entitlements.py` line 44).
4. **Mirror in the frontend** via the existing `features` field from `/api/auth` (`api/auth.py:220`). Use `UpgradeGate.tsx` for locked UI.
5. **Keep quotas separate** from features. New quotas for Pro and Premium (for example `ai_copilot_actions_per_month`) use `quotas.enforce` like the rest.
6. **Do not change `UNPAID_PLANS` or `housekeeping`** unless the new tier must lapse differently. Confirm new plan IDs in `billing.housekeeping` line 321 do not get downgraded by accident.

### Files that would change

| File | Change |
|---|---|
| `backend/app/services/plan_catalog.py` | New feature keys, new plan entries `pro` and `premium`, explicit `False` on existing plans |
| `backend/app/models/plan.py` | Comment only |
| `backend/scripts/seed_plans.py` | Seed new plans for new DBs |
| `backend/alembic/versions/` | New migration: insert `pro` and `premium`, set new feature keys to `false` on `starter`, `growth`, `free`, `trial`, `scale`, `enterprise`. Do not touch existing numeric values |
| `backend/app/services/entitlements.py` | Optional: helper `has_feature(db, tenant, key)` returning bool |
| `backend/app/services/ai/agent.py`, `services/automation/dispatcher.py`, `services/automation/flow_engine.py` | Enforce `ai_agent` (step 1) |
| `backend/app/api/*.py` (new routes) | `require_feature` on new routes |
| `backend/app/services/billing.py` | Only if the new plan's lapse differs. Check lines 37 and 321 |
| `frontend/src/lib/site/plans.ts`, `HomePricingSection.tsx`, `app/(site)/pricing/page.tsx` | Public pricing |
| `frontend/src/components/dashboard/UpgradeGate.tsx` | Show locked states for new features |

### Tests to prove Starter and Growth are unchanged

Add to `backend/tests/test_plans_admin.py` (or a new `test_plan_gating.py`):

1. For each existing plan (`starter`, `growth`, `free`, `trial`, `scale`, `enterprise`): `features_of(plan)` returns the same dict as before the change, except for new keys that are explicitly `False`. Snapshot the current dict and assert equality.
2. Every existing quota value for `starter` and `growth` is unchanged (snapshot test).
3. A Starter workspace gets 402 from each new route, with the upgrade payload.
4. A Growth workspace gets the same behaviour on every existing route (contacts, broadcasts, flows, AI replies) as on `main`. Run the existing test suite unchanged; it must pass with no edits.
5. Free workspace with BYOK: `ai_agent` gate returns "not included" (after the fix in step 1). Add a test that fails today, to show the gap is closed.
6. `housekeeping` does not move a `pro` or `premium` workspace to Free on the same rule as Starter/Growth, unless intended.

---

## 12. Summary

### Top 10 findings

1. Plans, quotas and feature switches are data in `plans` (`services/plan_catalog.py`), and admins edit them in the console. This is a good base for Pro and Premium.
2. Quotas are enforced in the backend through `quotas.enforce` in about 12 places. Coverage looks broad.
3. Feature gates exist for only six features. `ai_agent` is set on Free but **not enforced** on the server.
4. BYOK AI calls skip the included-reply quota by design (`agent._meter`).
5. Webhook signatures are verified for WhatsApp, Razorpay and integrations. Meta callbacks use HMAC. Fail-closed when secrets are missing.
6. Coexistence (echoes, history, contacts) is implemented and handled per change, with error isolation.
7. Broadcast sending is robust: atomic claim, per-recipient commit, rate-limit pause, RED-quality pause, advisory-lock leader.
8. Payment links have no link to conversations, campaigns or automations. Revenue attribution needs a schema change.
9. There is no general audit log and no Postgres row-level isolation. Tenant isolation depends on every query filtering `tenant_id`.
10. Rate limiting and the scheduler are per-process. Scale-out needs Redis and a proper queue.

### Top 5 risks

1. Unenforced `ai_agent` switch: Free workspaces can use AI with their own key.
2. Cross-tenant data leak if any query misses `tenant_id`. No database-level protection.
3. AI usage counter races (JSON read-modify-write) under concurrent replies.
4. In-memory rate limits and in-process background work break when running more than one instance.
5. Meta template and quality risk from any auto-resubmit or auto-send feature (Pro/Premium) without strict caps.

### Suggested phased build order

1. **Phase 0 (S):** fix `ai_agent` enforcement, add the feature-key snapshot tests from section 11. No new product behaviour. Starter and Growth stay as they are.
2. **Phase 1 (S–M):** owner daily briefing (f) on the existing team summary path, and the ROI funnel from existing data (e, without ₹ attribution).
3. **Phase 2 (M):** internal tools layer (b), then template autopilot (c) using it, with attempt caps.
4. **Phase 3 (M–L):** schema change on `payment_links` (conversation, campaign, automation source), then revenue autopilot (d) and full ROI attribution (e).
5. **Phase 4 (M):** playbooks (g).
6. **Phase 5 (L):** copilot (a) on top of the tools layer, with voice input and confirmation.
7. **Phase 6 (L):** outcome-based billing (h), after attribution is trustworthy and Razorpay recurring billing is designed.

---

## Open questions for the founder

1. Should `ai_agent` be blocked on Free for workspaces that use their own AI key, or is BYOK on Free intended?
2. Should the included AI replies quota also apply to BYOK, or is BYOK meant to be unlimited?
3. Do you want Pro and Premium to be Razorpay Subscriptions (recurring), or keep one-time orders per period like today?
4. Is there a booking or appointment model planned? Outcome billing and the ROI "bookings" metric depend on it, and none exists in the code.
5. Is the Meta Embedded Signup `featureType` (coexistence) already set in the frontend launch code? I did not verify that code.
6. Which tenant-isolation tests exist, if any, beyond the 14 test files? Is a per-route tenant check planned?
7. Should the owner daily briefing use a Meta utility template? Is one already approved for production?
8. Hosting for the frontend: is it Vercel, Railway, or something else? No frontend hosting config is in the repo.
9. Is there an opt-in field for contacts? I did not find one in `models/contact.py` during this pass.
10. Which Razorpay account and webhook URL setup is used in production for payment links (per-tenant integration URL or the platform URL)?
