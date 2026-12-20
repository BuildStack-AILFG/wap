# Phase 2C browser QA tools (dev only, not shipped)

Runs against the QA stack only: Postgres `wa_qa` on localhost:55433, backend on :8000, frontend on :3000,
the local fake Meta/AI server (`fake_meta.py`) on 127.0.0.1:8099. Nothing here calls Meta, Razorpay or an AI provider.

- `fake_meta.py` - local Graph API and Anthropic mock (logs to `fake_meta.log`)
- `walkthrough.mjs` - every plan: login, gates, main pages, screenshots
- `onboarding.mjs` - Pro and Premium: home card, intro banner, drafting, review gate, card toggles
- `golive.mjs` - Pro AI-only go-live; Premium review then Apply everything
- `flows.mjs` - contacts, inbox reply, broadcasts, templates, flows, AI actions, approvals (all five plans)

Run with `node <script>` from this folder. Results are written to `docs/qa/phase2c/`.
