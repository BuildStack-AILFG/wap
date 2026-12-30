// Plan labels on the sidebar: each Pro/Premium nav item shows its tier ("Premium", "Premium Plus") in the same violet pill as "New".
// Runs against the QA stack (frontend QA_BASE, default http://localhost:3100). Set QA_PASSWORD in the environment.
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";

const PASSWORD = process.env.QA_PASSWORD;
if (!PASSWORD) throw new Error("Set QA_PASSWORD (the QA owner password) in the environment.");
const BASE = process.env.QA_BASE || "http://localhost:3100";
const OUT = path.resolve("../docs/qa/release");
fs.mkdirSync(OUT, { recursive: true });

// Nav hrefs that are Pro/Premium features, and the tier each should show.
const EXPECT = {
  "/dashboard/ai-coach": "Premium",
  "/dashboard/ai-actions": "Premium",
  "/dashboard/roi": "Premium",
  "/dashboard/onboarding": "Premium",
  "/dashboard/revenue-autopilot": "Premium Plus",
};
// Base features that every paid plan includes: no tier label.
const NO_LABEL = ["/dashboard/ai-agent", "/dashboard/sales-reports", "/dashboard/conversation-analytics"];

const PLANS = [
  ["qa-starter@qa.example.com", "Starter"],
  ["qa-growth@qa.example.com", "Pro"],
  ["qa-pro@qa.example.com", "Premium"],
  ["qa-premium@qa.example.com", "Premium Plus"],
];

const browser = await chromium.launch({ channel: "chrome", headless: true });
const results = [];
let failed = 0;

for (const [email, planName] of PLANS) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill("#email", email);
  await page.fill("#password", PASSWORD);
  await page.click("button[type=submit]");
  await page.waitForURL(/\/dashboard/, { timeout: 30000 });
  // The sidebar renders only the group of the current page, so visit one page per group and merge what each shows.
  const labels = {};
  for (const route of ["/dashboard/ai-coach", "/dashboard/roi", "/dashboard/sales-reports", "/dashboard/conversation-analytics"]) {
    await page.goto(`${BASE}${route}`, { waitUntil: "networkidle" });
    await page.waitForTimeout(800);
    const seen = await page.evaluate(() => {
      const out = {};
      for (const a of document.querySelectorAll("a[href^='/dashboard/']")) {
        const href = a.getAttribute("href");
        const pill = [...a.querySelectorAll("span")].find((s) => s.className.includes("bg-violet-600") && s.className.includes("uppercase"));
        out[href] = pill ? pill.textContent.trim() : null;
      }
      return out;
    });
    Object.assign(labels, seen);
  }
  for (const [href, want] of Object.entries(EXPECT)) {
    const got = labels[href] ?? "(row not rendered)";
    const ok = got.toUpperCase() === want.toUpperCase();
    if (!ok) failed++;
    results.push({ plan: planName, href, want, got, ok });
    console.log(`${ok ? "PASS" : "FAIL"} ${planName}: ${href} shows "${got}" (want "${want}")`);
  }
  for (const href of NO_LABEL) {
    // null means the row rendered without a tier pill; a missing key means the row did not render at all.
    const rendered = href in labels;
    const ok = rendered && labels[href] === null;
    const got = !rendered ? "(row not rendered)" : labels[href] === null ? "no label" : labels[href];
    if (!ok) failed++;
    results.push({ plan: planName, href, want: "no label", got, ok });
    console.log(`${ok ? "PASS" : "FAIL"} ${planName}: ${href} ${ok ? "has no tier label" : `got "${got}"`}`);
  }
  await page.goto(`${BASE}/dashboard/roi`, { waitUntil: "networkidle" });
  await page.waitForTimeout(800);
  if (planName === "Pro") await page.screenshot({ path: path.join(OUT, "63_sidebar_tier_label_pro_plan.png"), clip: { x: 0, y: 0, width: 360, height: 900 } });
  if (planName === "Premium Plus") await page.screenshot({ path: path.join(OUT, "64_sidebar_tier_label_premium_plus.png"), clip: { x: 0, y: 0, width: 360, height: 900 } });
  await ctx.close();
}

fs.writeFileSync(path.join(OUT, "tier_label_results.json"), JSON.stringify({ at: new Date().toISOString(), results }, null, 2));
await browser.close();
console.log(`\n${results.length - failed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
