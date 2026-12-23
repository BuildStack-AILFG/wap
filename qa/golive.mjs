// Phase 2C go-live QA: Pro = AI-only go-live; Premium = review price/policy, then Apply everything. QA stack only.
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";

const BASE = "http://localhost:3000";
const OUT = path.resolve("../" + (process.env.QA_OUT ?? "docs/qa/phase2c"));
const PASSWORD = "QaPass!2026secure";
const checks = [];
const check = (plan, name, ok, evidence = "") => { checks.push({ plan, name, ok: !!ok, evidence }); console.log(ok ? "PASS" : "FAIL", plan, "-", name, evidence ? `(${evidence})` : ""); };

const browser = await chromium.launch({ channel: "chrome", headless: true });
for (const plan of ["pro", "premium"]) {
  const dir = path.join(OUT, plan);
  fs.mkdirSync(dir, { recursive: true });
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  const page = await ctx.newPage();
  const text = async () => (await page.innerText("body").catch(() => "")) || "";
  const settle = async (ms = 1500) => { await page.waitForLoadState("networkidle").catch(() => {}); await page.waitForTimeout(ms); };

  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill("#email", `qa-${plan}@qa.example.com`);
  await page.fill("#password", PASSWORD);
  await page.click("button[type=submit]");
  await page.waitForURL(/\/dashboard/, { timeout: 20000 });

  await page.goto(`${BASE}/dashboard/onboarding`, { waitUntil: "networkidle" }); await settle();
  // confirm industry if the run asks for it
  const sel = page.locator("select").filter({ has: page.locator("option[value='clinic']") });
  if ((await text()).includes("please confirm")) {
    await sel.first().selectOption("clinic"); await settle(1200);
  }
  if (plan === "premium") {
    // review the price and policy items: fill their text fields (blur saves the edit)
    const fields = page.locator("textarea");
    const n = await fields.count();
    let filled = 0;
    for (let k = 0; k < n; k++) {
      const el = fields.nth(k);
      const title = await el.evaluate((e) => e.closest("section")?.querySelector("h2")?.textContent ?? "");
      if (/price|polic/i.test(title) && (await el.isEnabled())) {
        await el.fill(/price/i.test(title) ? "Haircut 300 INR, colour 1500 INR" : "Refund within 24 hours of the visit");
        await el.press("Tab"); await settle(700); filled++;
      }
    }
    const enabledLeft = await page.locator("textarea:not([disabled])").count();
    check(plan, "price and policy fields accept a review (fields not yet applied are editable)", filled > 0 || enabledLeft === 0, `filled=${filled}`);
    await settle(1000);
  }
  const t0 = await text();
  let status = (t0.match(/Status: (queued|running|ready|failed)/) || [])[1];
  for (let k = 0; k < 40 && status !== "ready" && status !== "failed"; k++) {  // confirming the industry re-queues the run
    await page.waitForTimeout(5000); await page.getByRole("button", { name: "Refresh" }).click().catch(() => {}); await settle(400);
    status = ((await text()).match(/Status: (queued|running|ready|failed)/) || [])[1];
  }
  check(plan, "run is ready before go-live", status === "ready", `status=${status}`);
  await page.screenshot({ path: path.join(dir, plan === "pro" ? "18-golive-ready.png" : "18-golive-reviewed.png") });

  if (plan === "pro") {
    await page.getByRole("button", { name: "Turn on AI agent only" }).click(); await settle(800);
    await page.getByRole("dialog").getByRole("button", { name: "Confirm" }).click().catch(() => {}); await settle(3000);
    const t = await text();
    check(plan, "AI-only go-live completes", t.includes("Applied:"), (t.match(/Applied: \d+/) || [""])[0]);
    await page.screenshot({ path: path.join(dir, "19-golive-agent-only.png") });
  } else {
    await page.getByRole("button", { name: "Apply everything" }).click(); await settle(800);
    await page.getByRole("dialog").getByRole("button", { name: "Confirm" }).click().catch(() => {}); await settle(3500);
    const t = await text();
    check(plan, "Apply everything completes after review", t.includes("Applied:"), (t.match(/Applied: \d+/) || [""])[0]);
    check(plan, "summary says how many FAQs were left as drafts", /\d+ FAQs left for review/.test(t), (t.match(/\d+ FAQs left for review/) || ["none"])[0]);
    check(plan, "first campaign is created as pending approval (or waits on its template)", t.includes("Waiting for your approval: Check-up reminder") || t.includes("Check-up reminder: waits until its template"), "");
    await page.screenshot({ path: path.join(dir, "19-golive-apply-everything.png") });
  }

  // home card should be gone once a go-live has been applied
  await page.goto(`${BASE}/dashboard`, { waitUntil: "networkidle" }); await settle();
  check(plan, "home 'Set up with AI' card hidden after go-live", !(await text()).includes("Set up with AI:"));
  await page.screenshot({ path: path.join(dir, "20-home-after-golive.png") });
  await ctx.close();
}
await browser.close();
fs.writeFileSync(path.join(OUT, "golive-checks.json"), JSON.stringify(checks, null, 2));
console.log(`\n${checks.filter((c) => c.ok).length}/${checks.length} checks passed`);
