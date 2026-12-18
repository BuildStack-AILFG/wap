# Manual QA checklist (local dev only)

Plans on sale now: **Starter, Pro, Premium, Premium Plus**. Internal ids: `starter`, `growth` (shown as Pro), `pro` (shown as Premium), `premium` (shown as Premium Plus). Enterprise is off the price list.

Run against the local dev stack only: backend on `http://localhost:8000`, frontend on `http://localhost:3000`. Do not run this against production or any shared database. Use a throwaway workspace for each plan below.

How to get each plan on a test workspace:
- **Free:** sign up, then let the trial lapse, or set the plan to Free in the platform admin console.
- **Starter, Pro, Premium, Premium Plus:** sign in as a platform admin (your email must be in `PLATFORM_ADMIN_EMAILS`), open the workspace in the admin console and set the plan. Owners can buy Starter and Pro online. Premium and Premium Plus are online too, so an owner can buy them as well.

Tick each box. Note any mismatch with the "expected" line.

## 1. Free workspace

- [ ] Log in. Open `/dashboard/ai-agent`. **Expected:** the upgrade gate ("Not in your current plan", "AI agent") is shown, not the settings form.
- [ ] Try to switch AI **on** (from the AI settings page or any other place it is offered). **Expected:** the request is refused with an "Upgrade your plan" message.
- [ ] Open `/dashboard/templates`, click the AI draft button, write a description, submit. **Expected:** an upgrade message (HTTP 402), no draft.
- [ ] Open a contact and press the AI lead-score action. **Expected:** an error saying AI isn't included in this plan.
- [ ] Open `/dashboard/settings?tab=billing`. **Expected:** the four plans are offered as before. Free is not offered.
- [ ] Open `/dashboard/conversation-analytics` (a locked page). **Expected:** the upgrade gate says "Upgrade your plan to access Conversation analytics", with the chips **Starter, Pro, Premium, Premium Plus**.

## 2. Starter workspace

- [ ] Open `/dashboard/ai-agent`. **Expected:** the full settings form, no gate.
- [ ] Turn AI on with your own test key (use a test key only). **Expected:** saved.
- [ ] Open `/dashboard/templates`, use the AI draft button. **Expected:** a draft appears.
- [ ] Score a contact with AI. **Expected:** hot / warm / cold shown.
- [ ] Open a locked page such as `/dashboard/sales-reports`. **Expected:** it opens (Starter includes it).
- [ ] Open the billing tab. **Expected:** Starter at ₹799 monthly, Pro at ₹1,299 monthly, Premium at ₹2,999 and Premium Plus at ₹4,999, each with quarterly and yearly prices as set in the catalogue.

## 3. Pro workspace (the plan formerly called Growth)

- [ ] Open the billing tab. **Expected:** Pro is the current plan and is marked "Most popular" on the price list.
- [ ] Open `/dashboard/ai-agent`, the full form. **Expected:** unchanged from before.

## 4. Premium workspace (admin-assigned)

- [ ] Log in as the workspace owner. Open `/dashboard`. **Expected:** the page loads normally.
- [ ] Open the billing tab. **Expected:** Premium is the current plan. Premium Plus is offered as an upgrade.
- [ ] Open a feature gate for a Premium-tier feature (copilot, template autopilot, owner briefing, ROI dashboard, playbooks). **Expected:** when such a page exists, the gate reads "Available on Premium and Premium Plus". **Note:** none of these pages exists yet, so this step can't be done in the UI today.
- [ ] Open a Premium Plus-only feature gate (revenue autopilot, outcome billing). **Expected:** same gate as above, once such a page exists. Premium should **not** have access to these.

## 5. Premium Plus workspace (admin-assigned)

- [ ] Log in as the owner. **Expected:** every page loads, and the billing tab shows Premium Plus as the current plan.

## 6. Pricing page (logged out)

- [ ] Open `/pricing`. **Expected:** four cards in order: Starter, Pro, Premium, Premium Plus. Pro is highlighted. **No Enterprise card.**
- [ ] Read the FAQ. **Expected:** "What's the difference between the plans?" describes Starter, Pro, Premium and Premium Plus. No Enterprise FAQ.
- [ ] Page title and description mention four plans: Starter ₹799, Pro ₹1,299, Premium ₹2,999 and Premium Plus ₹4,999.

## 7. Platform admin console

- [ ] Open the plan editor. **Expected:** Starter, Pro, Premium and Premium Plus are listed. Every feature toggle is shown, including the seven new ones (copilot, template autopilot, revenue autopilot, ROI dashboard, owner briefing, playbooks, outcome billing).
- [ ] Open the workspace filters. **Expected:** Pro and Premium appear as filter options.
- [ ] Set a test workspace to `pro` (Premium). **Expected:** saved. Its features follow the Premium content.

## Results

Date: ____________  Tester: ____________

Any failures (paste the page, the step number and the expected vs actual):

-
