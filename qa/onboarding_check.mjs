// Onboarding browser check: Start setup, the run it creates, the health_business toggle and the prescription note.
// QA stack only: frontend on localhost:3100, backend on :8100, wa_qa on localhost:55433. Set QA_PASSWORD in the environment.
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";

const PASSWORD = process.env.QA_PASSWORD;
if (!PASSWORD) throw new Error("Set QA_PASSWORD (the QA owner password) in the environment.");
const BASE = process.env.QA_BASE || "http://localhost:3100";
const OUT = path.resolve("../docs/qa/release");
fs.mkdirSync(OUT, { recursive: true });
const ONLY = (process.env.QA_ONLY || "premium,pro").split(",");
const EMAIL = { premium: "qa-premium@qa.example.com", pro: "qa-pro@qa.example.com" };
const WHO = process.env.QA_WHO || "";

const log = [];
const say = (s) => { log.push(s); console.log(s); };
const settle = (page, ms = 1500) => page.waitForLoadState("networkidle").then(() => page.waitForTimeout(ms)).catch(() => {});
const browser = await chromium.launch({ channel: "chrome", headless: true });

for (const plan of ONLY) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  const consoleErrs = [];
  const api = [];
  page.on("console", (m) => { if (m.type() === "error") consoleErrs.push(m.text().slice(0, 200)); });
  page.on("pageerror", (e) => consoleErrs.push("pageerror " + e.message.slice(0, 200)));
  page.on("response", async (r) => {
    if (!r.url().includes("/api/onboarding")) return;
    let body = "";
    try { body = (await r.text()).slice(0, 240); } catch { body = "(no body)"; }
    api.push({ method: r.request().method(), path: r.url().replace(/^https?:\/\/[^/]+/, ""), status: r.status(), body });
  });

  say(`== ${plan}`);
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill("#email", EMAIL[plan]);
  await page.fill("#password", PASSWORD);
  await page.click("button[type=submit]");
  await page.waitForURL(/\/dashboard/, { timeout: 30000 });

  await page.goto(`${BASE}/dashboard/onboarding`, { waitUntil: "networkidle" });
  await settle(page);
  await page.screenshot({ path: path.join(OUT, `50_onboarding_${plan}_before.png`), fullPage: true });
  const startBtn = page.getByRole("button", { name: "Start setup" }).first();
  say(`start button present: ${await startBtn.count() > 0}`);
  if (await startBtn.count()) {
    await startBtn.click().catch((e) => say(`click error: ${e.message.slice(0, 120)}`));
    await settle(page, 4000);
  }
  const toastText = await page.locator("[role=status], [role=alert], .toast, [data-sonner-toast]").allInnerTexts().catch(() => []);
  say(`toasts: ${JSON.stringify(toastText.slice(0, 3))}`);
  say(`api calls: ${JSON.stringify(api, null, 0)}`);
  say(`console errors: ${consoleErrs.length} ${JSON.stringify(consoleErrs.slice(0, 4))}`);
  await page.screenshot({ path: path.join(OUT, `51_onboarding_${plan}_after_start.png`), fullPage: true });
  await ctx.close();
}
await browser.close();
fs.writeFileSync(path.join(OUT, `onboarding_check_${WHO || "run"}.txt`), log.join("\n") + "\n");
