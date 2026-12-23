// Browser QA walkthrough for Phase 2C. Targets the QA stack only (localhost:3000 -> localhost:8000 -> wa_qa).
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";

const BASE = "http://localhost:3000";
const OUT = path.resolve("../" + (process.env.QA_OUT ?? "docs/qa/phase2c"));
const PASSWORD = "QaPass!2026secure";
const PLANS = ["free", "starter", "growth", "pro", "premium"];
const PAGES = [
  ["dashboard", "/dashboard"],
  ["inbox", "/dashboard/inbox"],
  ["contacts", "/dashboard/contacts"],
  ["broadcasts", "/dashboard/broadcasts"],
  ["templates", "/dashboard/templates"],
  ["flow-builder", "/dashboard/flow-builder"],
  ["roi", "/dashboard/roi"],
  ["settings-briefing", "/dashboard/settings?tab=briefing"],
  ["ai-actions", "/dashboard/ai-actions"],
  ["onboarding", "/dashboard/onboarding"],
  ["whatsapp", "/dashboard/whatsapp"],
];

const results = {};
const browser = await chromium.launch({ channel: "chrome", headless: true });

for (const plan of PLANS) {
  const dir = path.join(OUT, plan);
  fs.mkdirSync(dir, { recursive: true });
  const email = `qa-${plan}@qa.example.com`;
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  const page = await ctx.newPage();
  const consoleErrors = [];
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text().slice(0, 200)); });
  const api402 = []; // T4: every HTTP 402 the page receives (a gated API route called without the feature)
  page.on("response", (res) => { if (res.status() === 402) api402.push(res.url().replace(/^https?:\/\/[^/]+/, "")); });
  const r = { login: "fail", pages: {}, consoleErrors, api402 };
  results[plan] = r;

  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill("#email", email);
  await page.fill("#password", PASSWORD);
  await page.click("button[type=submit]");
  try {
    await page.waitForURL(/\/dashboard/, { timeout: 20000 });
    r.login = "ok";
  } catch {
    r.loginError = (await page.locator("p.text-red-400").first().textContent().catch(() => "")) || page.url();
    await page.screenshot({ path: path.join(dir, "00-login-failed.png") });
    await ctx.close();
    continue;
  }
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(2000);
  await page.screenshot({ path: path.join(dir, "01-login-landing.png") });

  let i = 2;
  for (const [name, route] of PAGES) {
    await page.goto(`${BASE}${route}`, { waitUntil: "networkidle" }).catch(() => {});
    await page.waitForTimeout(700);
    const body = (await page.textContent("body").catch(() => "")) || "";
    const gated = body.includes("Upgrade your plan to access");
    const serverError = /Application error|Something went wrong|Internal Server Error/i.test(body);
    const file = `${String(i).padStart(2, "0")}-${name}.png`;
    await page.screenshot({ path: path.join(dir, file), fullPage: false });
    r.pages[name] = { url: page.url().replace(BASE, ""), gated, serverError, screenshot: `${process.env.QA_OUT ?? "docs/qa/phase2c"}/${plan}/${file}` };
    i++;
  }
  await ctx.close();
}
await browser.close();
fs.writeFileSync(path.join(OUT, "walkthrough-results.json"), JSON.stringify(results, null, 2));
for (const plan of PLANS) {
  const r = results[plan];
  console.log(plan, "login", r.login, r.loginError ?? "");
  for (const [n, p] of Object.entries(r.pages ?? {})) console.log("  ", n.padEnd(18), p.gated ? "GATED" : "open ", p.serverError ? "SERVER-ERROR" : "", p.url);
  console.log("   console errors:", r.consoleErrors.length, " 402 responses:", r.api402.length, [...new Set(r.api402)].join(" "));
}
