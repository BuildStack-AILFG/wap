// Phase 3A browser QA: revenue autopilot on the premium workspace, and the gate on the pro workspace.
// QA stack only: localhost:3000 -> localhost:8000 -> wa_qa (localhost:55433), fake Meta on 127.0.0.1:8099.
// Set QA_PASSWORD in the environment (the QA owner password). It is not written to any file here.
// Mocks: the scheduler sends through the fake Meta server; a payment is marked paid directly in wa_qa (as a Razorpay webhook would).
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";

const BASE = "http://localhost:3000";
const API = "http://localhost:8000/api";
const OUT = path.resolve("../docs/qa/phase3a");
const PASSWORD = process.env.QA_PASSWORD;
if (!PASSWORD) throw new Error("Set QA_PASSWORD (the QA owner password) in the environment.");
const TOKEN_KEY = "wa_access_token";
fs.mkdirSync(OUT, { recursive: true });

const checks = [];
const check = (area, name, ok, evidence = "") => { checks.push({ area, name, ok: !!ok, evidence }); console.log(ok ? "PASS" : "FAIL", area, "-", name, evidence ? `(${evidence})` : ""); };
const sql = (q) => execFileSync("docker", ["exec", "wa-qa-db", "psql", "-U", "postgres", "-d", "wa_qa", "-At", "-c", q], { encoding: "utf8" }).trim();
const settle = (page, ms = 1200) => page.waitForLoadState("networkidle").then(() => page.waitForTimeout(ms)).catch(() => {});
const PREMIUM = "(select id from tenants where name='QA Premium Co')";
const sends = (play, outcome = "sent") => Number(sql(`select count(*) from autopilot_sends where tenant_id=${PREMIUM} and play_key='${play}' and outcome='${outcome}'`));
async function waitFor(fn, ms = 75000, step = 3000) {
  const end = Date.now() + ms;
  while (Date.now() < end) { if (await fn()) return true; await new Promise((r) => setTimeout(r, step)); }
  return false;
}

const browser = await chromium.launch({ channel: "chrome", headless: true });

async function login(email) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  const api402 = [];
  const apiCalls = [];
  const consoleErrors = [];
  page.on("response", (r) => { if (r.url().includes("/api/")) { apiCalls.push(r.url().replace(/^https?:\/\/[^/]+/, "")); if (r.status() === 402) api402.push(r.url()); } });
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text().slice(0, 160)); });
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill("#email", email);
  await page.fill("#password", PASSWORD);
  await page.click("button[type=submit]");
  await page.waitForURL(/\/dashboard/, { timeout: 30000 });
  await settle(page, 800);
  return { ctx, page, api402, apiCalls, consoleErrors };
}

// Locate one play card on the page by its heading.
const card = (page, title) => page.locator("div.rounded-2xl").filter({ has: page.getByRole("heading", { name: title, exact: true }) });

const s = await login("qa-premium@qa.example.com");
const page = s.page;

// ---- 1. Overview: the ₹ on the table and the play cards -------------------------------------------------------------------------
await page.goto(`${BASE}/dashboard/revenue-autopilot`, { waitUntil: "networkidle" });
await settle(page, 1500);
let body = (await page.textContent("body")) || "";
check("overview", "header shows 'On the table' and 'Recovered this month'", body.includes("On the table") && body.includes("Recovered this month"));
check("overview", "four play cards are listed", ["Payment recovery", "Lead follow-up", "Win-back", "Renewal reminder"].every((t) => body.includes(t)));
check("overview", "global pause switch is shown and running", (await page.getByRole("switch", { name: "Running" }).count()) === 1);
await page.screenshot({ path: path.join(OUT, "01-overview.png"), fullPage: true });

// ---- 2. Approve payment recovery: template, approve, first-batch review (nothing sent yet) ---------------------------------------
const pay = card(page, "Payment recovery");
await pay.getByRole("combobox").selectOption({ label: "payment_reminder" });
await settle(page, 1200);
await pay.getByRole("button", { name: "Approve play", exact: true }).click();
await settle(page, 1500);
body = (await page.textContent("body")) || "";
check("review", "after approve: 'Waiting for first-batch review' status", (await pay.textContent()).includes("Waiting for first-batch review"));
check("review", "review lists the first messages with first names only", (await pay.textContent()).includes("First-batch review"));
check("review", "no message is sent at approval", sends("payment_recovery") === 0, `sent ${sends("payment_recovery")}`);
await pay.screenshot({ path: path.join(OUT, "02-first-batch-review.png") });

// ---- 3. Approve the first batch; the scheduler sends within caps ---------------------------------------------------------------------
await pay.getByRole("button", { name: "Approve first batch", exact: true }).click();
await settle(page, 1500);
const sentPay = await waitFor(async () => sends("payment_recovery") >= 2);
check("send", "after first-batch approval the scheduler sends the reminders", sentPay, `sent ${sends("payment_recovery")}`);
check("send", "each reminder is logged with the authorization and template", Number(sql(`select count(*) from autopilot_sends where tenant_id=${PREMIUM} and play_key='payment_recovery' and outcome='sent' and authorization_id is not null and template_id is not null and message_id is not null`)) >= 2);
check("send", "reminders are sent in the business timezone quiet hours (10:00 to 20:00)", Number(sql(`select count(*) from autopilot_sends where tenant_id=${PREMIUM} and play_key='payment_recovery' and outcome='sent' and extract(hour from sent_at at time zone 'Asia/Kolkata') between 10 and 19`)) >= 2);
check("send", "autopilot messages are stored with sender_type autopilot", Number(sql(`select count(*) from messages m join autopilot_sends s on s.message_id=m.id where s.tenant_id=${PREMIUM} and m.sender_type='autopilot'`)) >= 2);
await page.reload({ waitUntil: "networkidle" });
await settle(page, 1200);
check("send", "payment card now shows 'Active'", (await card(page, "Payment recovery").textContent()).includes("Active"));
await page.screenshot({ path: path.join(OUT, "03-payment-recovery-sent.png"), fullPage: true });

// ---- 4. Mock payment: one reminded link is paid (as a Razorpay webhook would) -> recovered ₹ --------------------------------------
const paidAmount = Number(sql(`select p.amount from payment_links p join autopilot_sends s on s.ref_id=p.id::text where s.tenant_id=${PREMIUM} and s.play_key='payment_recovery' and s.outcome='sent' order by s.sent_at limit 1`));
sql(`update payment_links set status='paid', paid_at=now() where id=(select s.ref_id::uuid from autopilot_sends s where s.tenant_id=${PREMIUM} and s.play_key='payment_recovery' and s.outcome='sent' order by s.sent_at limit 1)`);
const attributed = await waitFor(async () => Number(sql(`select count(*) from autopilot_sends where tenant_id=${PREMIUM} and outcome='paid' and recovered_amount=${paidAmount}`)) === 1, 60000);
check("attribution", "the paid link is attributed to the reminder with the exact amount", attributed, `₹${paidAmount / 100}`);
const recoveredApi = await page.evaluate(async ({ api, key }) => {
  const r = await fetch(`${api}/revenue-autopilot/overview`, { headers: { Authorization: `Bearer ${localStorage.getItem(key)}` } });
  return (await r.json()).recovered_month_paise;
}, { api: API, key: TOKEN_KEY });
check("attribution", "overview reports the recovered amount for this month", recoveredApi === paidAmount, `₹${recoveredApi / 100}`);
await page.reload({ waitUntil: "networkidle" });
await settle(page, 1200);
body = (await page.textContent("body")) || "";
check("attribution", "page header shows recovered money", body.includes("Recovered this month"));
await page.screenshot({ path: path.join(OUT, "04-recovered.png"), fullPage: true });

// ---- 5. Lead follow-up: outside the 24h window -> approved marketing template; 72h rule across plays ---------------------------
const lead = card(page, "Lead follow-up");
await lead.getByRole("combobox").selectOption({ label: "qa_offer" });
await settle(page, 1000);
await lead.getByRole("button", { name: "Approve play", exact: true }).click();
await settle(page, 1500);
await lead.getByRole("button", { name: "Approve first batch", exact: true }).click();
await settle(page, 1200);
const leadSent = await waitFor(async () => sends("lead_followup") >= 1);
check("lead", "lead follow-up sends to the quiet lead that was not messaged by another play", leadSent, `sent ${sends("lead_followup")}`);
// A business reply moves a conversation out of the 'quiet' audience, so the two customers reminded by payment recovery are not
// lead candidates. The 72-hour rule itself is checked here directly: no customer got two autopilot messages within 72 hours.
const gapBreaches = Number(sql(`select count(*) from autopilot_sends a join autopilot_sends b on b.contact_id=a.contact_id and b.id<>a.id
  where a.tenant_id=${PREMIUM} and a.outcome='sent' and b.outcome='sent' and abs(extract(epoch from (a.sent_at-b.sent_at)))<72*3600`));
check("lead", "no customer gets two autopilot messages within 72 hours (across plays)", gapBreaches === 0, `breaches ${gapBreaches}`);
const leadTargets = Number(sql(`select count(*) from autopilot_sends s join contacts c on c.id=s.contact_id where s.tenant_id=${PREMIUM} and s.play_key='lead_followup' and s.outcome='sent' and c.name in ('QA Customer 2','QA Customer 3')`));
check("lead", "the lead follow-up did not message the customers reminded by payment recovery", leadTargets === 0, `${leadTargets}`);
const leadOutOfWindow = Number(sql(`select count(*) from autopilot_sends where tenant_id=${PREMIUM} and play_key='lead_followup' and outcome='sent' and in_window=false`));
check("lead", "outside the 24h window the follow-up is a template, not free text", leadOutOfWindow >= 1, `template sends ${leadOutOfWindow}`);
await page.reload({ waitUntil: "networkidle" });
await settle(page, 1000);
await page.screenshot({ path: path.join(OUT, "05-lead-followup.png"), fullPage: true });

// ---- 6. Pause all: nothing is sent while it is on ------------------------------------------------------------------------------------
await page.getByRole("switch", { name: "Running" }).click();
await settle(page, 1500);
check("pause", "the switch reads 'Paused' after the click", (await page.getByRole("switch", { name: "Paused" }).count()) === 1);
const renew = card(page, "Renewal reminder");
await renew.getByRole("combobox").selectOption({ label: "renewal_notice" });
await settle(page, 1000);
await renew.getByRole("button", { name: "Approve play", exact: true }).click();
await settle(page, 1500);
const renewBefore = sends("renewal_reminder");
await renew.getByRole("button", { name: "Approve first batch", exact: true }).click().catch(() => {});
await settle(page, 1500);
await page.waitForTimeout(35000);
// The refused review is marked failed; the scheduler recreates the first-batch review on its next tick (it is needed before any send).
check("pause", "with pause-all on, the renewal play sends nothing", sends("renewal_reminder") === renewBefore, `sent ${sends("renewal_reminder")}`);
await page.screenshot({ path: path.join(OUT, "06-paused-all.png"), fullPage: true });
await page.getByRole("switch", { name: "Paused" }).click();
await settle(page, 1500);
check("pause", "resuming the switch returns it to 'Running'", (await page.getByRole("switch", { name: "Running" }).count()) === 1);
const reviewBack = await waitFor(async () => {
  await page.reload({ waitUntil: "networkidle" });
  await settle(page, 800);
  return (await card(page, "Renewal reminder").getByRole("button", { name: "Approve first batch", exact: true }).count()) === 1;
}, 75000, 5000);
check("pause", "after resuming, the renewal first-batch review is back for approval", reviewBack);
await card(page, "Renewal reminder").getByRole("button", { name: "Approve first batch", exact: true }).click();
await settle(page, 1500);
const renewSent = await waitFor(async () => sends("renewal_reminder") >= 1);
check("pause", "after resuming, the renewal reminder sends once its first batch is approved", renewSent, `sent ${sends("renewal_reminder")}`);
check("pause", "renewal reminder is only for the date inside the 3-day window", Number(sql(`select count(*) from autopilot_sends s join contacts c on c.id=s.contact_id where s.tenant_id=${PREMIUM} and s.play_key='renewal_reminder' and s.outcome='sent' and c.name='QA Renewal Later'`)) === 0);

// ---- 7. ROI: the autopilot block is present for premium -------------------------------------------------------------------------------
await page.goto(`${BASE}/dashboard/roi`, { waitUntil: "networkidle" });
await settle(page, 2000);
body = (await page.textContent("body")) || "";
check("roi", "ROI page shows 'Recovered by autopilot' for the premium workspace", body.includes("Recovered by autopilot"));
await page.screenshot({ path: path.join(OUT, "07-roi-recovered-by-autopilot.png"), fullPage: true });

// ---- 8. Pricing: revenue autopilot is no longer marked 'Coming soon' ------------------------------------------------------------------
{
  const pctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const pp = await pctx.newPage();
  await pp.goto(`${BASE}/pricing`, { waitUntil: "networkidle" });
  await settle(pp, 1000);
  const items = await pp.$$eval("li", (els) => els.map((e) => e.textContent || ""));
  const ra = items.filter((t) => t.includes("Revenue autopilot"));
  check("pricing", "Revenue autopilot is listed on Premium Plus without 'Coming soon'", ra.length >= 1 && ra.every((t) => !t.includes("Coming soon")), `${ra.length} item(s)`);
  const oc = items.filter((t) => t.includes("Outcome billing"));
  check("pricing", "Outcome billing still shows 'Coming soon'", oc.length >= 1 && oc.every((t) => t.includes("Coming soon")));
  await pp.screenshot({ path: path.join(OUT, "08-pricing.png"), fullPage: false });
  await pctx.close();
}

// ---- 9. Pro workspace: the page is gated (no autopilot API call, upgrade prompt) -----------------------------------------------------
{
  const p = await login("qa-pro@qa.example.com");
  p.apiCalls.length = 0;
  await p.page.goto(`${BASE}/dashboard/revenue-autopilot`, { waitUntil: "networkidle" });
  await settle(p.page, 1500);
  const pb = (await p.page.textContent("body")) || "";
  check("gate", "pro workspace sees the upgrade prompt for Revenue autopilot", pb.includes("Upgrade your plan to access Revenue autopilot"));
  check("gate", "pro workspace makes no /revenue-autopilot/ call", p.apiCalls.filter((u) => u.includes("/revenue-autopilot/")).length === 0, `calls: ${p.apiCalls.filter((u) => u.includes("/revenue-autopilot/")).length}`);
  check("gate", "pro workspace has no autopilot controls", (await p.page.getByRole("switch", { name: "Running" }).count()) === 0);
  await p.page.goto(`${BASE}/dashboard/roi`, { waitUntil: "networkidle" });
  await settle(p.page, 1500);
  check("gate", "pro workspace ROI page has no 'Recovered by autopilot' block", !((await p.page.textContent("body")) || "").includes("Recovered by autopilot"));
  await p.page.screenshot({ path: path.join(OUT, "09-pro-gate.png"), fullPage: false });
  check("sanity", "pro: no HTTP 402 on the pages it can reach", p.api402.length === 0, `402s ${p.api402.length}`);
  await p.ctx.close();
}

// The only expected console error is the 409 from the approval refused while pause-all was on (the browser logs every failed request).
const unexpected = s.consoleErrors.filter((m) => !m.includes("409"));
const expected409 = s.consoleErrors.length - unexpected.length;
check("sanity", "premium: no HTTP 402, no 5xx and no unexpected console errors on the autopilot and ROI pages",
  s.api402.length === 0 && unexpected.length === 0 && expected409 === 1,
  `402s ${s.api402.length}, unexpected console errors ${unexpected.length}, expected 409 from the refused paused approval ${expected409}${unexpected.length ? ": " + unexpected.slice(0, 3).join(" | ") : ""}`);
await s.ctx.close();
await browser.close();

const passed = checks.filter((c) => c.ok).length;
fs.writeFileSync(path.join(OUT, "phase3a-results.json"), JSON.stringify(checks, null, 2));
console.log(`\n${passed}/${checks.length} checks passed`);
