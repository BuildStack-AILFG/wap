// Phase 2D browser QA: pricing copy, ROI figures, briefing form, O2 approval after a signed template webhook, max_templates block,
// and a check that the 402 detector really catches a gated call. QA stack only: localhost:3000 -> localhost:8000 -> wa_qa.
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";

const BASE = "http://localhost:3000";
const API = "http://localhost:8000/api";
const OUT = path.resolve("../" + (process.env.QA_OUT ?? "docs/qa/phase2d"));
const PASSWORD = "QaPass!2026secure";
const TOKEN_KEY = "wa_access_token";
fs.mkdirSync(OUT, { recursive: true });

const checks = [];
const check = (area, name, ok, evidence = "") => { checks.push({ area, name, ok: !!ok, evidence }); console.log(ok ? "PASS" : "FAIL", area, "-", name, evidence ? `(${evidence})` : ""); };
const sql = (q) => execFileSync("docker", ["exec", "wa-qa-db", "psql", "-U", "postgres", "-d", "wa_qa", "-At", "-c", q], { encoding: "utf8" }).trim();
const settle = (page, ms = 1200) => page.waitForLoadState("networkidle").then(() => page.waitForTimeout(ms)).catch(() => {});
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const browser = await chromium.launch({ channel: "chrome", headless: true });

// ---- A. Public pricing page (no login) ------------------------------------------------------------------------------------------
{
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  await page.goto(`${BASE}/pricing`, { waitUntil: "networkidle" });
  await page.waitForTimeout(800);
  const t = (await page.textContent("body")) || "";
  await page.screenshot({ path: path.join(OUT, "pricing.png"), fullPage: true });
  check("pricing", "Starter copy", t.includes("Everything a small team needs to start on WhatsApp: shared inbox, broadcasts, chatbots and an AI agent."));
  check("pricing", "Pro copy", t.includes("For growing teams running campaigns and automation every day. More numbers, seats and contacts."));
  check("pricing", "Premium copy", t.includes("Your AI business assistant. Set up in 5 minutes from your own chats, write and fix templates with AI, get a daily WhatsApp briefing and see the ₹ TalkForGrow brings in."));
  check("pricing", "Premium Plus copy", t.includes("Your AI revenue manager. Everything in Premium, plus automatic payment recovery, lead follow-ups and win-back campaigns."));
  check("pricing", "Coming soon shown for revenue autopilot and outcome billing", t.includes("Coming soon") && t.includes("Revenue autopilot") && t.includes("Outcome billing"));
  for (const old of ["Both plans include every feature", "Every plan has every feature", "every feature we offer", "Every feature included", "with every feature included"]) {
    check("pricing", `outdated line gone: "${old}"`, !t.includes(old));
  }
  await ctx.close();
}

async function login(email) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  const page = await ctx.newPage();
  const consoleErrors = [];
  const api402 = [];
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text().slice(0, 200)); });
  page.on("response", (r) => { if (r.status() === 402) api402.push(r.url().replace(/^https?:\/\/[^/]+/, "")); });
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill("#email", email);
  await page.fill("#password", PASSWORD);
  await page.click("button[type=submit]");
  await page.waitForURL(/\/dashboard/, { timeout: 30000 });
  await settle(page, 1500);
  const token = await page.evaluate((k) => window.localStorage.getItem(k), TOKEN_KEY);
  return { ctx, page, token, consoleErrors, api402 };
}
const apiGet = async (token, p) => {
  const r = await fetch(`${API}${p}`, { headers: { Authorization: `Bearer ${token}` } });
  return { status: r.status, body: await r.json().catch(() => null) };
};

// ---- B. Premium workspace: ROI figures and the owner briefing form --------------------------------------------------------------
{
  const s = await login("qa-premium@qa.example.com");
  await s.page.goto(`${BASE}/dashboard/roi`, { waitUntil: "networkidle" });
  await settle(s.page, 1500);
  const roiText = (await s.page.textContent("body")) || "";
  const api = await apiGet(s.token, "/analytics/roi");
  const r = api.body ?? {};
  check("roi", "ROI API answers for the premium workspace", api.status === 200, `status ${api.status}`);
  const fmt = (n) => Number(n ?? 0).toLocaleString("en-IN");
  const figures = { conversations: r.conversations, leads: r.leads, hot_leads: r.hot_leads, links_paid: r.revenue?.links_paid, links_created: r.revenue?.links_created };
  const shown = Object.entries(figures).filter(([, v]) => v !== undefined && v !== null);
  const missing = shown.filter(([, v]) => !roiText.includes(fmt(v))).map(([k, v]) => `${k}=${v}`);
  check("roi", "ROI page shows the seeded figures from the API", shown.length > 0 && missing.length === 0,
    `checked ${shown.map(([k, v]) => `${k}=${v}`).join(", ")}${missing.length ? `; not shown: ${missing.join(", ")}` : ""}`);
  check("roi", "ROI page shows no error", !/Couldn't load the ROI report/.test(roiText));
  await s.page.screenshot({ path: path.join(OUT, "roi.png"), fullPage: true });

  await s.page.goto(`${BASE}/dashboard/settings?tab=briefing`, { waitUntil: "networkidle" });
  await settle(s.page, 1500);
  const hours = await s.page.evaluate(() => {
    const sel = [...document.querySelectorAll("select")].find((x) => [...x.options].some((o) => o.textContent?.startsWith("06:00")));
    return sel ? [...sel.options].map((o) => o.value) : null;
  });
  const expected = Array.from({ length: 18 }, (_, i) => String(i + 6));
  check("briefing", "send-hour picker offers 06:00 to 23:00 only", JSON.stringify(hours) === JSON.stringify(expected), hours ? `${hours.length} options, first ${hours[0]}, last ${hours.at(-1)}` : "picker not found");
  const toggle = s.page.getByRole("switch", { name: "Send the daily briefing" });
  await toggle.click();
  await s.page.getByRole("button", { name: "Save", exact: true }).click();
  await settle(s.page, 1200);
  let bt = (await s.page.textContent("body")) || "";
  check("briefing", "enabling without the opt-in box is refused", bt.includes("Tick the owner opt-in box to turn the daily briefing on."));
  await s.page.screenshot({ path: path.join(OUT, "briefing-opt-in-refused.png") });
  await s.page.reload({ waitUntil: "networkidle" });
  await settle(s.page, 1200);
  await s.page.getByRole("switch", { name: "Send the daily briefing" }).click();
  await s.page.getByLabel("Owner's WhatsApp number").fill("");
  await s.page.locator("label", { hasText: "The owner has agreed" }).locator("input[type=checkbox]").check();
  await s.page.getByRole("button", { name: "Save", exact: true }).click();
  await settle(s.page, 1200);
  bt = (await s.page.textContent("body")) || "";
  check("briefing", "opt-in without an owner number is refused", bt.includes("Tick the owner opt-in box to turn the daily briefing on."));
  await s.page.reload({ waitUntil: "networkidle" });
  await settle(s.page, 1200);
  await s.page.getByRole("switch", { name: "Send the daily briefing" }).click();
  await s.page.getByLabel("Owner's WhatsApp number").fill("+91 98765 43210");
  await s.page.getByLabel("Owner's name").fill("Asha");
  await s.page.locator("label", { hasText: "The owner has agreed" }).locator("input[type=checkbox]").check();
  await s.page.getByRole("button", { name: "Save", exact: true }).click();
  await settle(s.page, 1500);
  bt = (await s.page.textContent("body")) || "";
  check("briefing", "enabling with the opt-in and a number is saved", bt.includes("Briefing settings saved") || bt.includes("Opted in"));
  // Leave the workspace as it was: withdraw the opt-in and switch off.
  await s.page.reload({ waitUntil: "networkidle" });
  await settle(s.page, 1000);
  await s.page.getByRole("switch", { name: "Send the daily briefing" }).click().catch(() => {});
  await s.page.locator("label", { hasText: "The owner has agreed" }).locator("input[type=checkbox]").uncheck().catch(() => {});
  await s.page.getByRole("button", { name: "Save", exact: true }).click().catch(() => {});
  await settle(s.page, 800);

  // ---- O2: a waiting first campaign gets one pending approval after its template is approved (signed mock webhook) ----------
  const campName = sql("select i.payload->>'name' from onboarding_items i join onboarding_runs r on r.id=i.run_id join tenants t on t.id=r.tenant_id where t.name='QA Premium Co' and i.type='first_campaign' limit 1");
  const tplName = sql("select i.payload->>'template' from onboarding_items i join onboarding_runs r on r.id=i.run_id join tenants t on t.id=r.tenant_id where t.name='QA Premium Co' and i.type='first_campaign' limit 1");
  sql(`update onboarding_items i set status='waiting', applied_ref='{"waiting_for":"${tplName}"}' from onboarding_runs r, tenants t where r.id=i.run_id and t.id=r.tenant_id and t.name='QA Premium Co' and i.type='first_campaign'`);
  sql(`update whatsapp_templates w set status='pending' from tenants t where t.id=w.tenant_id and t.name='QA Premium Co' and w.name='${tplName}'`);
  const sends = async () => ((await apiGet(s.token, "/ai-actions/pending")).body?.items ?? []).filter((x) => x.tool === "send_broadcast");
  const before = (await sends()).length;
  const helperEnv = { ...process.env, PYTHONIOENCODING: "utf-8" };
  const webhook = () => JSON.parse(execFileSync(path.resolve("../backend/.venv/Scripts/python.exe"),
    ["../qa/send_template_status.py", "QA Premium Co", tplName, "APPROVED"], { cwd: path.resolve("../backend"), env: helperEnv, encoding: "utf8" }).trim().split("\n").pop());
  const first = webhook();
  check("O2", "signed APPROVED webhook is accepted", first.status === 200, `status ${first.status}`);
  await sleep(1500);
  const afterFirst = (await sends()).length;
  check("O2", "one pending send approval appears for the waiting campaign", afterFirst === before + 1, `before ${before}, after ${afterFirst}`);
  const dup1 = webhook();
  await sleep(800);
  const afterDup = (await sends()).length;
  check("O2", "a repeated approval webhook adds nothing (idempotent)", dup1.status === 200 && afterDup === afterFirst, `status ${dup1.status}, approvals ${afterDup}`);
  const status = sql(`select i.status from onboarding_items i join onboarding_runs r on r.id=i.run_id join tenants t on t.id=r.tenant_id where t.name='QA Premium Co' and i.type='first_campaign' limit 1`);
  check("O2", "campaign item moves to applied", status === "applied", `status ${status}`);
  await s.page.goto(`${BASE}/dashboard/ai-actions`, { waitUntil: "networkidle" });
  await settle(s.page, 1500);
  const at = (await s.page.textContent("body")) || "";
  check("O2", "AI actions page shows the approval for the campaign", at.includes(campName), `looking for "${campName}"`);
  await s.page.screenshot({ path: path.join(OUT, "ai-actions-after-template-approval.png"), fullPage: true });
  check("sanity", "premium workspace had no 402 responses", s.api402.length === 0, `${s.api402.length}`);
  await s.ctx.close();
}

// ---- C. Starter workspace: max_templates block message --------------------------------------------------------------------------
{
  const s = await login("qa-starter@qa.example.com");
  const list = (await apiGet(s.token, "/templates")).body ?? [];
  const count = Array.isArray(list) ? list.length : (list.items ?? []).length;
  sql(`update tenants set quotas_override = '{"max_templates": ${count}}'::json where name='QA Starter Co'`);
  await s.page.goto(`${BASE}/dashboard/templates`, { waitUntil: "networkidle" });
  await settle(s.page, 1200);
  await s.page.getByRole("button", { name: /new template/i }).first().click();
  await settle(s.page, 800);
  await s.page.getByLabel("Name").first().fill("qa_limit_check");
  await s.page.getByLabel("Body").first().fill("Hi {{1}}, checking the template limit.");
  const sample = s.page.getByPlaceholder("Example").first();
  if (await sample.count()) await sample.fill("Asha");
  await s.page.getByRole("button", { name: "Save draft" }).click();
  await settle(s.page, 1500);
  const t = (await s.page.textContent("body")) || "";
  check("templates", `new template blocked at the limit of ${count} with the upgrade message`,
    t.includes(`Your plan allows ${count} templates. Upgrade your plan to add more.`), `limit ${count}`);
  await s.page.screenshot({ path: path.join(OUT, "template-limit-blocked.png") });
  sql(`update tenants set quotas_override = '{}'::json where name='QA Starter Co'`);
  await s.ctx.close();
}

// ---- D. T4 detector sanity on the Free plan: a gated call must be recorded as 402 ------------------------------------------------
{
  const s = await login("qa-free@qa.example.com");
  const onLoad = s.api402.length;
  check("T4", "Free dashboard load sends no gated call (no 402)", onLoad === 0, `${onLoad}`);
  // Checked before the deliberate probe below, which is itself expected to log a 402 in the browser console.
  check("T4", "Free console has no 402 errors", !s.consoleErrors.some((e) => e.includes("402")), `${s.consoleErrors.length} console errors: ${JSON.stringify(s.consoleErrors).slice(0, 200)}`);
  const status = await s.page.evaluate(async (k) => (await fetch("http://localhost:8000/api/analytics/overview?days=7", { headers: { Authorization: `Bearer ${window.localStorage.getItem(k)}` } })).status, TOKEN_KEY);
  await sleep(500);
  check("T4", "detector: a gated call on Free is recorded as 402", status === 402 && s.api402.length === onLoad + 1, `status ${status}, recorded ${s.api402.length - onLoad}`);
  await s.ctx.close();
}

await browser.close();
const passed = checks.filter((c) => c.ok).length;
fs.writeFileSync(path.join(OUT, "phase2d-results.json"), JSON.stringify(checks, null, 2));
console.log(`\n${passed}/${checks.length} checks passed`);
