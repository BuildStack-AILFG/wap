// Onboarding end to end in the browser: the setup run, the health_business toggle and the prescription note, confirmed after a reload.
// QA stack only: frontend on localhost:3100, backend on :8100, wa_qa on localhost:55433. Set QA_PASSWORD in the environment.
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";

const PASSWORD = process.env.QA_PASSWORD;
if (!PASSWORD) throw new Error("Set QA_PASSWORD (the QA owner password) in the environment.");
const BASE = process.env.QA_BASE || "http://localhost:3100";
const OUT = path.resolve("../docs/qa/release");
fs.mkdirSync(OUT, { recursive: true });
const EMAIL = { premium: "qa-premium@qa.example.com", pro: "qa-pro@qa.example.com" };
const results = [];
const check = (plan, name, ok, detail = "") => { results.push({ plan, name, ok: !!ok, detail }); console.log(`${ok ? "PASS" : "FAIL"} [${plan}] ${name}${detail ? " — " + detail : ""}`); };
const settle = (page, ms = 1500) => page.waitForLoadState("networkidle").then(() => page.waitForTimeout(ms)).catch(() => {});
const browser = await chromium.launch({ channel: "chrome", headless: true });

for (const plan of ["premium", "pro"]) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  const errs = [];
  page.on("console", (m) => { if (m.type() === "error") errs.push(m.text().slice(0, 160)); });
  page.on("pageerror", (e) => errs.push("pageerror " + e.message.slice(0, 160)));
  const calls = [];
  page.on("response", (r) => { if (r.url().includes("/api/ai/health-business") || r.url().includes("/onboarding/runs/")) calls.push(`${r.request().method()} ${r.url().replace(/^https?:\/\/[^/]+/, "")} ${r.status()}`); });

  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill("#email", EMAIL[plan]);
  await page.fill("#password", PASSWORD);
  await page.click("button[type=submit]");
  await page.waitForURL(/\/dashboard/, { timeout: 30000 });

  await page.goto(`${BASE}/dashboard/onboarding`, { waitUntil: "networkidle" });
  await settle(page, 2000);
  const toggle = page.getByRole("switch", { name: "Health business" });
  check(plan, "setup run card shows the health toggle", (await toggle.count()) > 0);
  check(plan, "health toggle starts off", (await toggle.count()) > 0 && (await toggle.getAttribute("aria-checked")) === "false");
  check(plan, "no prescription note while the toggle is off", (await page.getByText(/Prescription medicines can.t be sold/).count()) === 0);
  await page.screenshot({ path: path.join(OUT, `52_onboarding_${plan}_run_card.png`), fullPage: true });

  await toggle.click();
  await settle(page, 2000);
  check(plan, "health toggle saves (PUT /api/ai/health-business 200)", calls.some((c) => c.startsWith("PUT /api/ai/health-business 200")), calls.join("; "));
  check(plan, "prescription note shows when on", (await page.getByText(/Prescription medicines can.t be sold/).count()) > 0);
  await page.screenshot({ path: path.join(OUT, `53_onboarding_${plan}_health_on.png`), fullPage: true });

  const industry = page.getByLabel(/^Industry:/).first();
  if (await industry.count()) {
    await industry.selectOption("clinic");
    await settle(page, 2500);
    check(plan, "industry confirmed as Clinic", calls.some((c) => c.includes("/industry") && c.endsWith(" 200")) || (await page.getByText(/Industry: confirmed/).count()) > 0, calls.join("; "));
  } else {
    check(plan, "industry select on the run card", false, "not found");
  }

  await page.reload({ waitUntil: "networkidle" });
  await settle(page, 2000);
  const after = page.getByRole("switch", { name: "Health business" });
  check(plan, "health toggle is still on after a reload", (await after.getAttribute("aria-checked")) === "true");
  check(plan, "prescription note still shows after a reload", (await page.getByText(/Prescription medicines can.t be sold/).count()) > 0);
  await page.screenshot({ path: path.join(OUT, `54_onboarding_${plan}_after_reload.png`), fullPage: true });

  check(plan, "0 console errors on the onboarding page", errs.length === 0, errs.slice(0, 3).join(" | "));
  await ctx.close();
}
await browser.close();
fs.writeFileSync(path.join(OUT, "onboarding_e2e_results.json"), JSON.stringify({ at: new Date().toISOString(), results }, null, 2));
const failed = results.filter((r) => !r.ok).length;
console.log(`\n${results.length - failed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
