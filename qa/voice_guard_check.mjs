// Voice transcript in the inbox, the guard card on the AI coach page, and the Set up with AI icon in the sidebar.
// QA stack only: frontend on localhost:3100, backend on :8100 (QA_BASE and QA_API_URL can override). Set QA_PASSWORD in the environment.
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";

const PASSWORD = process.env.QA_PASSWORD;
if (!PASSWORD) throw new Error("Set QA_PASSWORD (the QA owner password) in the environment.");
const BASE = process.env.QA_BASE || "http://localhost:3100";
const OUT = path.resolve("../docs/qa/release");
fs.mkdirSync(OUT, { recursive: true });

const results = [];
const check = (name, ok, detail = "") => { results.push({ name, ok: !!ok, detail }); console.log(`${ok ? "PASS" : "FAIL"} ${name}${detail ? " — " + detail : ""}`); };
const settle = (page, ms = 1500) => page.waitForLoadState("networkidle").then(() => page.waitForTimeout(ms)).catch(() => {});

const browser = await chromium.launch({ channel: "chrome", headless: true });
const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
const page = await ctx.newPage();
const errs = [];
page.on("console", (m) => { if (m.type() === "error") errs.push(m.text().slice(0, 160)); });
page.on("pageerror", (e) => errs.push("pageerror " + e.message.slice(0, 160)));
const guardCalls = [];
page.on("response", (r) => { if (r.url().includes("/api/ai-coach/guards")) guardCalls.push(r.status()); });

await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
await page.fill("#email", "qa-premium@qa.example.com");
await page.fill("#password", PASSWORD);
await page.click("button[type=submit]");
await page.waitForURL(/\/dashboard/, { timeout: 30000 });

// Sidebar: the Set up with AI item (Compass icon)
await settle(page, 1000);
const setupLink = page.locator("a[href='/dashboard/onboarding']").first();
check("sidebar shows the Set up with AI item", (await setupLink.count()) > 0);
await page.screenshot({ path: path.join(OUT, "60_sidebar_set_up_with_ai.png"), fullPage: false, clip: { x: 0, y: 0, width: 360, height: 420 } });

// Inbox: the voice note shows its transcript
await page.goto(`${BASE}/dashboard/inbox`, { waitUntil: "networkidle" });
await settle(page, 1500);
await page.getByText("QA Voice Two", { exact: true }).first().click().catch(() => {});
await settle(page, 1500);
const transcript = await page.getByText("Do you have the Saturday batch timings?").first().isVisible().catch(() => false);
check("inbox shows the voice transcript", transcript);
await page.screenshot({ path: path.join(OUT, "61_inbox_voice_transcript.png"), fullPage: true });

// AI coach: the guard card
await page.goto(`${BASE}/dashboard/ai-coach`, { waitUntil: "networkidle" });
await settle(page, 2000);
const card = await page.getByText("Guard replies, last 7 days").first().isVisible().catch(() => false);
check("AI coach shows the guard reply card", card, `guards API status ${guardCalls.join(",")}`);
check("guard card shows its four counts", (await page.getByText("Out-of-scope refusals").count()) > 0 && (await page.getByText("Health handoffs").count()) > 0 && (await page.getByText("Blocked commerce").count()) > 0 && (await page.getByText("Blocked AI replies").count()) > 0);
await page.screenshot({ path: path.join(OUT, "62_ai_coach_guard_card.png"), fullPage: true });

check("0 console errors", errs.length === 0, errs.slice(0, 3).join(" | "));
fs.writeFileSync(path.join(OUT, "voice_guard_results.json"), JSON.stringify({ at: new Date().toISOString(), results, consoleErrors: errs }, null, 2));
await browser.close();
const failed = results.filter((r) => !r.ok).length;
console.log(`\n${results.length - failed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
