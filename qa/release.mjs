// Release-candidate browser smoke (Phase 3C): owner reply pauses the AI, Resume AI, health toggle, plan gates, pages load with 0 console errors.
// QA stack only: frontend on localhost:3100 (built with NEXT_PUBLIC_API_URL=http://localhost:8100/api), backend on :8100, wa_qa on localhost:55433,
// fake Meta on 127.0.0.1:8099. Set QA_PASSWORD in the environment (the QA owner password). It is not written to any file here.
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";

const PASSWORD = process.env.QA_PASSWORD;
if (!PASSWORD) throw new Error("Set QA_PASSWORD (the QA owner password) in the environment.");

const BASE = process.env.QA_BASE || "http://localhost:3100";
const OUT = path.resolve("../docs/qa/release");
fs.mkdirSync(OUT, { recursive: true });

const checks = [];
const consoleErrors = [];
const check = (area, name, ok, detail = "") => {
  checks.push({ area, name, ok: !!ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"} [${area}] ${name}${detail ? " — " + detail : ""}`);
};
const notRun = (area, name, why) => { checks.push({ area, name, ok: null, detail: why }); console.log(`NOT RUN [${area}] ${name} — ${why}`); };
const settle = (page, ms = 1200) => page.waitForLoadState("networkidle").then(() => page.waitForTimeout(ms)).catch(() => {});
const shot = (page, name) => page.screenshot({ path: path.join(OUT, `${name}.png`), fullPage: true });

const browser = await chromium.launch({ channel: "chrome", headless: true });

async function login(email) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  const errs = [];
  page.on("console", (m) => { if (m.type() === "error") errs.push(`${page.url()} :: ${m.text()}`); });
  page.on("pageerror", (e) => errs.push(`${page.url()} :: pageerror ${e.message}`));
  const apiStatus = [];
  page.on("response", (r) => { if (r.url().includes("/api/")) apiStatus.push({ status: r.status(), path: r.url().replace(/^https?:\/\/[^/]+/, "") }); });
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill("#email", email);
  await page.fill("#password", PASSWORD);
  await page.click("button[type=submit]");
  await page.waitForURL(/\/dashboard/, { timeout: 30000 });
  await settle(page, 800);
  return { ctx, page, errs, apiStatus };
}

// ---- Growth (Pro): inbox owner reply pauses the AI; Resume AI clears it -----------------------------------------------------
const growth = await login("qa-growth@qa.example.com");
await growth.page.goto(`${BASE}/dashboard/inbox`, { waitUntil: "networkidle" });
await settle(growth.page, 1500);
await growth.page.getByText("QA Customer 1", { exact: true }).first().click().catch(() => {});
await settle(growth.page, 1500);
const composer = growth.page.getByLabel("Message", { exact: true }).first();
if (await composer.count()) {
  await composer.fill("QA smoke: owner reply");
  await composer.press("Enter");
  await settle(growth.page, 2000);
  const banner = growth.page.getByText("AI paused — you replied").first();
  const shown = await banner.isVisible().catch(() => false);
  check("inbox", "owner reply shows 'AI paused — you replied'", shown);
  await shot(growth.page, "01_inbox_ai_paused");
  if (shown) {
    await growth.page.getByRole("button", { name: "Resume AI" }).first().click();
    await settle(growth.page, 1500);
    check("inbox", "Resume AI clears the banner", !(await growth.page.getByText("AI paused — you replied").first().isVisible().catch(() => false)));
    await shot(growth.page, "02_inbox_resumed");
  }
} else {
  notRun("inbox", "owner reply pauses the AI", "no conversation with a composer was found in the seeded inbox");
}

// Growth: pages that the plan includes load (no error state)
for (const [route, name] of [["roi", "ROI"], ["revenue-autopilot", "Revenue autopilot"], ["ai-coach", "AI coach"], ["ai-actions", "AI actions"], ["onboarding", "Onboarding"]]) {
  await growth.page.goto(`${BASE}/dashboard/${route}`, { waitUntil: "networkidle" });
  await settle(growth.page, 1200);
  const body = (await growth.page.locator("body").innerText().catch(() => "")) || "";
  const broken = /Application error|Something went wrong|Unhandled Runtime Error/i.test(body);
  check("pages", `${name} loads on Pro`, !broken);
  await shot(growth.page, `10_${route}_pro`);
}

// Growth: onboarding health toggle (only shows once there is a setup run)
await growth.page.goto(`${BASE}/dashboard/onboarding`, { waitUntil: "networkidle" });
await settle(growth.page, 1200);
if (!(await growth.page.getByText("Health business (clinic, dental or medical)").count())) {
  const start = growth.page.getByRole("button", { name: "Start setup" }).first();
  if (await start.count()) { await start.click().catch(() => {}); await settle(growth.page, 3000); }
}
const healthToggle = growth.page.getByText("Health business (clinic, dental or medical)").first();
if (await healthToggle.count()) {
  check("onboarding", "health_business toggle shows on the summary", await healthToggle.isVisible().catch(() => false));
  await shot(growth.page, "20_onboarding_health_toggle");
} else {
  notRun("onboarding", "health_business toggle + prescription note", "no onboarding run exists in the seeded QA workspace; the toggle appears on the run card");
}

// ---- Premium: reviews card, voice transcript, AI coach ---------------------------------------------------------------------
const prem = await login("qa-premium@qa.example.com");
await prem.page.goto(`${BASE}/dashboard/ai-actions`, { waitUntil: "networkidle" });
await settle(prem.page, 1500);
check("reviews", "Reviews card shows on AI actions (Premium)", await prem.page.getByRole("heading", { name: "Reviews", exact: true }).first().isVisible().catch(() => false));
await shot(prem.page, "30_ai_actions_reviews");
await prem.page.goto(`${BASE}/dashboard/ai-coach`, { waitUntil: "networkidle" });
await settle(prem.page, 1500);
await shot(prem.page, "31_ai_coach_premium");
await prem.page.goto(`${BASE}/dashboard/inbox`, { waitUntil: "networkidle" });
await settle(prem.page, 1500);
const voiceConv = prem.page.getByText("QA Voice Two").first();
if (await voiceConv.count()) {
  await voiceConv.click().catch(() => {});
  await settle(prem.page, 1500);
  check("voice", "voice note transcript shows in the inbox", await prem.page.getByText("Do you have the Saturday batch timings?").first().isVisible().catch(() => false));
  await shot(prem.page, "32_inbox_voice_transcript");
} else {
  notRun("voice", "voice transcript in the inbox", "qa/phase3b_voice.py posts to port 8000 and this QA backend runs on 8100; the transcript path is covered by the Phase 3B suite tests");
}

// ---- Starter: voice banner hidden, gates ----------------------------------------------------------------------------------
const starter = await login("qa-starter@qa.example.com");
await starter.page.goto(`${BASE}/dashboard/inbox`, { waitUntil: "networkidle" });
await settle(starter.page, 1200);
const starterBodyText = (await starter.page.locator("body").innerText().catch(() => "")) || "";
check("voice", "voice banner hidden on Starter", !/voice notes?.*(upgrade|available on)/i.test(starterBodyText));
await starter.page.goto(`${BASE}/dashboard/ai-coach`, { waitUntil: "networkidle" });
await settle(starter.page, 1500);
const gated = starter.apiStatus.some((s) => s.status === 402) || /upgrade/i.test((await starter.page.locator("body").innerText().catch(() => "")));
check("gates", "AI coach is gated on Starter", gated);
await shot(starter.page, "40_ai_coach_starter_gate");

// ---- Console errors across the whole run -----------------------------------------------------------------------------------
for (const s of [growth, prem, starter]) consoleErrors.push(...s.errs);
check("console", "0 console errors across all pages", consoleErrors.length === 0, consoleErrors.slice(0, 5).join(" | "));

fs.writeFileSync(path.join(OUT, "results.json"), JSON.stringify({ at: new Date().toISOString(), checks, consoleErrors }, null, 2));
await browser.close();
const failed = checks.filter((c) => c.ok === false).length;
const notRunCount = checks.filter((c) => c.ok === null).length;
console.log(`\n${checks.length - failed - notRunCount} passed, ${failed} failed, ${notRunCount} not run`);
process.exit(failed ? 1 : 0);
