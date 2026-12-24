// Phase 3B browser QA: voice notes in the inbox, the Reviews card, the AI coach (run, accept, knowledge), and the plan gates.
// QA stack only: localhost:3000 -> localhost:8000 -> wa_qa (localhost:55433), fake Meta and AI on 127.0.0.1:8099.
// Set QA_PASSWORD in the environment (the QA owner password). It is not written to any file here.
// Voice notes are posted with qa/phase3b_voice.py (signed webhook, mock speech-to-text). Nothing calls a real provider.
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";

const BASE = "http://localhost:3000";
const OUT = path.resolve("../docs/qa/phase3b");
const PASSWORD = process.env.QA_PASSWORD;
if (!PASSWORD) throw new Error("Set QA_PASSWORD (the QA owner password) in the environment.");
fs.mkdirSync(OUT, { recursive: true });

const checks = [];
const check = (area, name, ok, evidence = "") => { checks.push({ area, name, ok: !!ok, evidence }); console.log(ok ? "PASS" : "FAIL", area, "-", name, evidence ? `(${evidence})` : ""); };
const sql = (q) => execFileSync("docker", ["exec", "wa-qa-db", "psql", "-U", "postgres", "-d", "wa_qa", "-At", "-c", q], { encoding: "utf8" }).trim();
const settle = (page, ms = 1200) => page.waitForLoadState("networkidle").then(() => page.waitForTimeout(ms)).catch(() => {});
const PREMIUM = "(select t.id from tenants t join tenant_memberships m on m.tenant_id=t.id join users u on u.id=m.user_id where u.email='qa-premium@qa.example.com' limit 1)";
const shot = (page, name) => page.screenshot({ path: path.join(OUT, `${name}.png`), fullPage: true });

const browser = await chromium.launch({ channel: "chrome", headless: true });

async function login(email) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  const api402 = [];
  const api200 = [];
  page.on("response", (r) => {
    if (!r.url().includes("/api/")) return;
    if (r.status() === 402) api402.push(r.url().replace(/^https?:\/\/[^/]+/, ""));
    else if (r.status() === 200) api200.push(r.url().replace(/^https?:\/\/[^/]+/, ""));
  });
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill("#email", email);
  await page.fill("#password", PASSWORD);
  await page.click("button[type=submit]");
  await page.waitForURL(/\/dashboard/, { timeout: 30000 });
  await settle(page, 800);
  return { ctx, page, api402, api200 };
}

// ---- 1. Premium: the voice note in the inbox shows its transcript --------------------------------------------------------------
const prem = await login("qa-premium@qa.example.com");
const page = prem.page;
await page.goto(`${BASE}/dashboard/inbox`, { waitUntil: "networkidle" });
await settle(page, 1500);
const convo = page.getByText("QA Voice Two").first();
if (await convo.count()) await convo.click().catch(() => {});
await settle(page, 1500);
const transcriptShown = await page.getByText("Do you have the Saturday batch timings?").first().isVisible().catch(() => false);
check("voice", "inbox shows the transcript under the voice note", transcriptShown);
await shot(page, "01_inbox_voice_transcript");
const aiReplyStored = Number(sql(`select count(*) from messages m join conversations c on c.id=m.conversation_id where c.tenant_id=${PREMIUM} and m.direction='out' and m.body like 'QA mock AI reply%'`)) > 0;
check("voice", "AI replied to the transcript as text", aiReplyStored);

// ---- 2. Premium: the Reviews card on AI actions --------------------------------------------------------------------------------
await page.goto(`${BASE}/dashboard/ai-actions`, { waitUntil: "networkidle" });
await settle(page, 1500);
const reviewsCard = await page.getByRole("heading", { name: "Reviews", exact: true }).first().isVisible().catch(() => false);
check("reviews", "Reviews card shows on AI actions for premium", reviewsCard);
const linkInput = page.getByPlaceholder("https://g.page/r/your-business/review").first();
if (await linkInput.count()) {
  await linkInput.fill("https://g.page/r/qa-premium-co/review");
  await page.getByRole("button", { name: "Save", exact: true }).first().click();
  await settle(page, 1500);
}
const linkSaved = Number(sql(`select count(*) from tenants where id=${PREMIUM} and settings->'review_engine'->>'google_review_url' like 'https://g.page/%'`)) > 0;
check("reviews", "owner saves a valid Google review link (validated server-side)", linkSaved);
const card = page.locator("div.rounded-2xl").filter({ has: page.getByRole("heading", { name: "Reviews", exact: true }) }).first();
await card.scrollIntoViewIfNeeded().catch(() => {});
await shot(page, "02_reviews_card");

// ---- 3. Premium: AI coach report, accept one suggestion, check the knowledge base ----------------------------------------------
await page.goto(`${BASE}/dashboard/ai-coach`, { waitUntil: "networkidle" });
await settle(page, 1200);
const knowledgeBefore = Number(sql(`select count(*) from knowledge_sources where tenant_id=${PREMIUM}`));
const buildBtn = page.getByRole("button", { name: /Build this week's report/ }).first();
if (await buildBtn.count()) { await buildBtn.click(); await settle(page, 3000); }
const acceptBtn = page.getByRole("button", { name: "Accept and add" }).first();
const hasDraft = await acceptBtn.count();
check("coach", "report shows with at least one draft FAQ", hasDraft > 0);
await shot(page, "03_ai_coach_report");
if (hasDraft) {
  await acceptBtn.click();
  await settle(page, 2500);
}
const knowledgeAfter = Number(sql(`select count(*) from knowledge_sources where tenant_id=${PREMIUM}`));
check("coach", "accepting a draft adds one knowledge source (through the executor)", hasDraft > 0 && knowledgeAfter === knowledgeBefore + 1, `${knowledgeBefore} -> ${knowledgeAfter}`);
await shot(page, "04_ai_coach_after_accept");

// ---- 4. Gates: starter and growth get 402 on the coach; pro and premium get 200 ------------------------------------------------
for (const [label, email, want] of [["starter", "qa-starter@qa.example.com", 402], ["growth", "qa-growth@qa.example.com", 402], ["pro", "qa-pro@qa.example.com", 200]]) {
  const s = await login(email);
  await s.page.goto(`${BASE}/dashboard/ai-coach`, { waitUntil: "networkidle" });
  await settle(s.page, 1500);
  // A plan without the feature shows the upgrade screen (UpgradeGate) and never calls the coach API; the API itself returns 402 (checked in backend tests).
  const locked = await s.page.getByText("Upgrade your plan to access AI coach").first().isVisible().catch(() => false);
  const gotCode = label === "pro" ? s.api200.some((u) => u.includes("/ai-coach/reports/latest")) : locked;
  check("gates", `${label} ${want === 402 ? "sees the upgrade screen" : "can open the coach (200)"}`, gotCode);
  await shot(s.page, `05_gate_${label}_ai_coach`);
  await s.ctx.close();
}

await prem.ctx.close();
await browser.close();

const failed = checks.filter((c) => !c.ok);
fs.writeFileSync(path.join(OUT, "results.json"), JSON.stringify(checks, null, 2));
console.log(`\n${checks.length - failed.length}/${checks.length} checks passed`);
if (failed.length) process.exitCode = 1;
