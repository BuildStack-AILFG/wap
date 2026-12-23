# Staging sandbox tests: real Meta, real webhooks, Razorpay test mode, real AI key

Purpose: prove the parts the automated suite cannot reach, using real external sandboxes on a **staging** deployment. Automated tests use fakes (`wa_test`, a fake Meta server, a mock AI). This plan uses the real services in their test modes.

Run this only on staging. Never use a production business number, production Razorpay keys or customer data.

## 0. Setup (once)

| Item | How | Expected |
|------|-----|----------|
| Staging deployment | Staging copy of the release build (`docs/RELEASE_PLAN.md`), its own database | Reachable at its staging URL; `GET /api/health` is OK |
| Meta test number | A WhatsApp Business test number in your Meta app (Meta's test number, or a spare business number you own) | Shows as connected in TalkForGrow after Embedded Signup |
| Meta app | App in development mode, with the webhook pointing at the staging backend (`/api/webhooks/...`) | Meta's webhook verification succeeds |
| Test contacts | Two phones you own, opted in to WhatsApp messages from the test number | They can receive test messages |
| Razorpay | Test-mode keys (`RAZORPAY_KEY_ID` test key, secret, webhook secret) | Test payment links are created |
| AI provider | A real provider key for staging only (`AI_GATEWAY_API_KEY` or `ANTHROPIC_API_KEY`), with a spending limit set on the provider account | AI calls succeed; check the provider dashboard shows them |
| Platform briefing number | `PLATFORM_WA_PHONE_NUMBER_ID`, `PLATFORM_WA_ACCESS_TOKEN` set to the test number's values | Briefing messages can be sent from the platform number |

Record for each test: date, staging build commit, tester, result (pass, fail or blocked), and screenshots or message IDs.

## 1. Meta test number and real webhooks

1. Connect the test number through Embedded Signup (section 3 covers the redirect). Then open the WhatsApp page.
   - **Expected:** the account shows connected, its status is "active", and templates sync from Meta (Sync templates).
2. Send a message from a test phone to the test number.
   - **Expected:** the message appears in the inbox within a few seconds; a delivery receipt for any reply the AI sends appears as sent, then delivered.
   - Check Meta's webhook log: the event is delivered and returns 200.
3. Send a message with a wrong signature (for example with `curl` and a bad `x-hub-signature-256`).
   - **Expected:** HTTP 401 `Invalid signature.` The message is not stored.
4. Repeat the same webhook payload twice (same Meta message id).
   - **Expected:** the second delivery is ignored as a duplicate; the message appears once.

## 2. Coexistence onboarding on a test business number

Coexistence lets a business keep using its existing WhatsApp Business app while connecting the number to the API. Use a spare business number that already has the WhatsApp Business app on a test phone.

1. In TalkForGrow, start Embedded Signup with the coexistence option on (the page sends `featureType: whatsapp_business_app_onboarding`).
2. Complete the Meta flow on the test phone.
   - **Expected:** the connection succeeds, and the app stays usable from the WhatsApp Business app for that number.
3. Send a message from the WhatsApp Business app to a test contact, then send one from TalkForGrow.
   - **Expected:** both work. Messages from the app do not break the API connection, and the inbox shows both sides as the platform sees them.
4. Disconnect and reconnect the account.
   - **Expected:** reconnect works without creating a duplicate account record.

## 3. Embedded Signup redirect to onboarding

1. As a workspace on a plan with the playbooks feature (for example Pro), connect a number through Embedded Signup from the WhatsApp page.
   - **Expected:** after the connection, the browser goes to `/dashboard/onboarding?intro=1`.
2. As a workspace on a plan without the playbooks feature (for example Free), connect a number.
   - **Expected:** no redirect to onboarding. The browser stays on the WhatsApp page, and the network tab shows no call to `/onboarding/...` (no gated call).

## 4. Owner briefing with an approved template

Prerequisite: the platform briefing template is created in Meta (default name `daily_business_summary`, language `en`) and **approved**. Then set `PLATFORM_BRIEFING_TEMPLATE_APPROVED=true` on staging and restart.

1. As the owner, open Settings → Owner briefing. Enter the owner's own test number and name. Tick the opt-in box. Choose an hour (06:00 to 23:00) and turn the briefing on. Save.
   - **Expected:** "Briefing settings saved". The opt-in shows the date.
2. Trigger a briefing for the workspace (run the scheduler at the chosen hour, or use the admin trigger if you have one on staging).
   - **Expected:** the owner's test phone receives the approved template with yesterday's numbers. The message id is in the logs.
3. Turn the opt-in off (untick and save).
   - **Expected:** the briefing turns off; no further briefings are sent.
4. Reply STOP from the owner's phone to the platform number.
   - **Expected:** the opt-in is withdrawn and the briefing stays off.
5. Negative test: set `PLATFORM_BRIEFING_TEMPLATE_APPROVED=false`, restart, trigger a briefing.
   - **Expected:** nothing is sent. The log says the briefing template is not approved.

## 5. Razorpay test-mode payment links and plan checkout and renewal

Use Razorpay test mode and its published test card. Do not use a real card.

1. **Payment link.** As an owner, create a payment link from Integrations or Billing for a test amount.
   - **Expected:** a test-mode link is created and opens the Razorpay test checkout.
2. Pay the link with the test card.
   - **Expected:** Razorpay's webhook marks the link paid; the link shows "paid" in TalkForGrow within a minute, and the scheduler poll does not raise an error in the logs.
3. **Plan checkout.** As a workspace on Free, quote and check out the Pro plan (monthly).
   - **Expected:** a quote with GST, then a Razorpay test checkout. After the test payment, the workspace shows the Pro plan and its template limit (25 for Growth shown as Pro; check the name shown).
4. **Renewal of the current plan (O6).** Set the workspace's plan to a hidden plan (for example by an admin assignment of `scale` or `enterprise`). Then quote and check out renewal of that same plan.
   - **Expected:** the quote is allowed (not 403). A purchase of a different hidden plan is refused with "This plan is not available yet."
5. **Expiry.** Let a test subscription expire (or set the end date in the past on staging).
   - **Expected:** the workspace moves to the grace state and then to the expired state at the right times, with the plan features locked accordingly.

## 6. Real AI provider key for onboarding and autopilot

Use the real staging key with a spending limit.

1. Start onboarding for a clinic workspace: enter a real public website, the owner answers (services, hours, policy, offers, prices) and start the run.
   - **Expected:** the run finishes. Owner-answered FAQs are "ready" with the owner's exact text. Unanswered FAQs are "needs review" with an AI draft. The AI call count on the run is at most the cap (default 6).
2. Check the provider dashboard.
   - **Expected:** the calls match the run's AI call count (refused calls are not counted and not sent).
3. Set `onboarding_ai_calls_per_run` to 1 in the platform settings and run a second onboarding.
   - **Expected:** one AI call, then the rest of the FAQ drafts become one "AI couldn't draft your FAQs" retry card. Retry respects the cap (refused with a clear message once it is reached).
4. Empty audience (waiting for contacts): run go-live on a clinic workspace with no contacts in "Not seen in 180+ days", and with the template approved.
   - **Expected:** the first campaign shows "Waiting for contacts — add contacts to this segment or change the audience" on the onboarding page and the AI actions page, with a link. No campaign is sent. After adding a contact that fits and re-running go-live, one pending approval appears on the AI actions page. Approve it only if you want to send to the test phone.

## 7. Template autopilot: ask and auto, with a deliberately rejected template

1. As an owner, open AI actions and choose **Ask me first**.
2. Create a template that Meta will reject on purpose (for example a body that breaks Meta's rules, such as a promotional message in the UTILITY category). Submit it.
   - **Expected:** Meta marks it rejected (the status webhook arrives). The AI actions page shows a pending "Submit template to Meta" fix for approval, and nothing is sent to Meta without approval.
3. Approve the fix.
   - **Expected:** the rewritten template is submitted. The autopilot counts it toward the daily limit. Repeat rejections stop after the per-template limit.
4. Choose **Send fixes automatically**. Create another deliberately rejected template.
   - **Expected:** the rewrite is submitted to Meta without an approval step. The fix counts toward the daily limit. The AI actions log records each automatic action.
5. Reject the automatic fix path on purpose (a limit reached, or a second rejection of the same template).
   - **Expected:** no further automatic attempts for that template; the owner is told in the AI actions log.

## 8. Recording the results

| Section | Pass | Fail | Blocked | Notes / screenshots |
|---------|------|------|---------|---------------------|
| 1. Meta test number and webhooks | | | | |
| 2. Coexistence onboarding | | | | |
| 3. Embedded Signup redirect | | | | |
| 4. Owner briefing | | | | |
| 5. Razorpay test mode and renewal | | | | |
| 6. Real AI key for onboarding | | | | |
| 7. Template autopilot ask and auto | | | | |

Do not mark a section pass unless every expected result in it was seen. A blocked section (for example, no Meta test number) must say what blocked it.
