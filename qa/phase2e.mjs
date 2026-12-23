// Phase 2E browser QA: waiting-for-contacts status on onboarding and AI actions (pro), no onboarding call on a plan without it (starter),
// and the revised copy on the homepage. QA stack only: localhost:3000 -> localhost:8000 -> wa_qa.
// The waiting state is set directly in wa_qa (the real go-live path is covered by backend tests); this script checks the UI only.
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";

const BASE = "http://localhost:3000";
const API = "http://localhost:8000/api";
const OUT = path.resolve("../" + (process.env.QA_OUT ?? "docs/qa/phase2e"));
const PASSWORD = "QaPass!2026secure";
const TOKEN_KEY = "wa_access_token";
const WAIT_TEXT = "Waiting for contacts — add contacts to this segment or change the audience";
fs.mkdirSync(OUT, { recursive: true });

const checks = [];
const check = (area, name, ok, evidence = "") => { checks.push({ area, name, ok: !!ok, evidence }); console.log(ok ? "PASS" : "FAIL", area, "-", name, evidence ? `(${evidence})` : ""); };
const sql = (q) => execFileSync("docker", ["exec", "wa-qa-db", "psql", "-U", "postgres", "-d", "wa_qa", "-At", "-c", q], { encoding: "utf8" }).trim();
const settle = (page, ms = 1200) => page.waitForLoadState("networkidle").then(() => page.waitForTimeout(ms)).catch(() => {});

// Put the Pro workspace's first campaign into the state the go-live step leaves it in when its audience has no contacts.
sql(`update onboarding_items i set status='waiting', applied_ref='{"waiting_kind":"contacts","segment":"Not seen in 180+ days"}'
     from onboarding_runs r, tenants t where r.id=i.run_id and t.id=r.tenant_id and t.name='QA Pro Co' and i.type='first_campaign'`);

const browser = await chromium.launch({ channel: "chrome", headless: true });

async function login(email) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  const page = await ctx.newPage();
  const requests = [];
  const api402 = [];
  const consoleErrors = [];
  page.on("request", (r) => { if (r.url().includes("/api/")) requests.push(r.url().replace(/^https?:\/\/[^/]+/, "")); });
  page.on("response", (r) => { if (r.status() === 402) api402.push(r.url()); });
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text().slice(0, 160)); });
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill("#email", email);
  await page.fill("#password", PASSWORD);
  await page.click("button[type=submit]");
  await page.waitForURL(/\/dashboard/, { timeout: 30000 });
  await settle(page, 800);
  return { ctx, page, requests, api402, consoleErrors };
}

// ---- Homepage copy --------------------------------------------------------------------------------------------------------------
{
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  await page.goto(BASE, { waitUntil: "networkidle" });
  await page.waitForTimeout(800);
  const t = (await page.textContent("body")) || "";
  check("copy", "homepage shows the core-product claim, not 'every feature'", t.includes("The core product on every paid plan") && !/every feature/i.test(t));
  await page.screenshot({ path: path.join(OUT, "homepage-value-strip.png"), fullPage: false });
  await ctx.close();
}

// ---- Pro workspace: the waiting status on the onboarding page and the AI actions page --------------------------------------------
{
  const s = await login("qa-pro@qa.example.com");
  await s.page.goto(`${BASE}/dashboard/onboarding`, { waitUntil: "networkidle" });
  await settle(s.page, 1500);
  const ot = (await s.page.textContent("body")) || "";
  check("waiting", "onboarding page: first campaign badge says 'Waiting for contacts'", ot.includes("Waiting for contacts"));
  check("waiting", "onboarding page: full status sentence and link are shown", ot.includes(WAIT_TEXT) && ot.includes("Open contacts"));
  await s.page.screenshot({ path: path.join(OUT, "onboarding-waiting-for-contacts.png"), fullPage: true });

  await s.page.goto(`${BASE}/dashboard/ai-actions`, { waitUntil: "networkidle" });
  await settle(s.page, 1500);
  const at = (await s.page.textContent("body")) || "";
  check("waiting", "AI actions page: 'First campaign on hold' card with the status sentence", at.includes("First campaign on hold") && at.includes(WAIT_TEXT));
  await s.page.screenshot({ path: path.join(OUT, "ai-actions-waiting-for-contacts.png"), fullPage: true });
  check("sanity", "pro: no HTTP 402 and no console errors on these pages", s.api402.length === 0 && s.consoleErrors.length === 0,
    `402s ${s.api402.length}, console errors ${s.consoleErrors.length}`);
  await s.ctx.close();
}

// ---- Starter workspace (no playbooks feature): AI actions must not call onboarding at all (T4) ------------------------------------
{
  const s = await login("qa-starter@qa.example.com");
  s.requests.length = 0;
  await s.page.goto(`${BASE}/dashboard/ai-actions`, { waitUntil: "networkidle" });
  await settle(s.page, 1500);
  const onboardingCalls = s.requests.filter((u) => u.includes("/onboarding/"));
  check("T4", "starter AI actions page makes no /onboarding/ call", onboardingCalls.length === 0, `calls: ${onboardingCalls.length}`);
  check("T4", "starter AI actions page shows no waiting card", !((await s.page.textContent("body")) || "").includes("First campaign on hold"));
  check("sanity", "starter: no HTTP 402 on the AI actions page", s.api402.length === 0, `${s.api402.length}`);
  await s.ctx.close();
}

await browser.close();
const passed = checks.filter((c) => c.ok).length;
fs.writeFileSync(path.join(OUT, "phase2e-results.json"), JSON.stringify(checks, null, 2));
console.log(`\n${passed}/${checks.length} checks passed`);
