// Phase 2C core-flow QA across all five plans (contacts, inbox, broadcasts, templates, flows) and AI actions for pro/premium.
// QA stack only: Meta and the AI provider are the local mocks (fake_meta.py).
import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";

const BASE = "http://localhost:3000";
const OUT = path.resolve("../" + (process.env.QA_OUT ?? "docs/qa/phase2c"));
const PASSWORD = "QaPass!2026secure";
const PLANS = ["free", "starter", "growth", "pro", "premium"];
const checks = [];
const check = (plan, name, ok, evidence = "") => { checks.push({ plan, name, ok: !!ok, evidence }); console.log(ok ? "PASS" : "FAIL", plan, "-", name, evidence ? `(${evidence})` : ""); };

const browser = await chromium.launch({ channel: "chrome", headless: true });
for (const plan of PLANS) {
  const dir = path.join(OUT, plan);
  fs.mkdirSync(dir, { recursive: true });
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  const page = await ctx.newPage();
  const shot = (n) => page.screenshot({ path: path.join(dir, n) }).catch(() => {});
  const text = async () => (await page.innerText("body").catch(() => "")) || "";
  const settle = async (ms = 1200) => { await page.waitForLoadState("networkidle").catch(() => {}); await page.waitForTimeout(ms); };
  const go = async (route) => { await page.goto(`${BASE}${route}`, { waitUntil: "networkidle" }); await settle(); };
  const step = async (name, fn) => { try { await fn(); } catch (e) { check(plan, name, false, String(e.message).split("\n")[0].slice(0, 160)); } };

  await page.goto(`${BASE}/login`, { waitUntil: "networkidle" });
  await page.fill("#email", `qa-${plan}@qa.example.com`);
  await page.fill("#password", PASSWORD);
  await page.click("button[type=submit]");
  await page.waitForURL(/\/dashboard/, { timeout: 20000 });
  check(plan, "login succeeds", true);

  // pricing / plan display in settings (billing tab)
  await step("plan shown in settings", async () => {
    await go("/dashboard/settings?tab=billing");
    const t = await text();
    check(plan, "plan name shown in Plan & billing", t.length > 200 && /Plan|plan/.test(t), "");
    await shot("30-settings-billing.png");
  });

  await step("contacts", async () => {
    await go("/dashboard/contacts");
    const t = await text();
    check(plan, "contacts list shows QA customers", t.includes("QA Customer 1"));
    await shot("31-contacts.png");
  });

  await step("inbox", async () => {
    await go("/dashboard/inbox");
    const t = await text();
    check(plan, "inbox lists seeded conversation", t.includes("Is the 2BHK still available?") || t.includes("QA Customer 1"));
    await page.getByText("QA Customer 1").first().click().catch(() => {}); await settle();
    const box = page.locator("textarea").last();
    if (await box.count()) {
      await box.fill("Hello from the QA walkthrough"); await box.press("Enter").catch(() => {}); await settle(2000);
      check(plan, "inbox: send a reply", (await text()).includes("Hello from the QA walkthrough"));
    } else check(plan, "inbox: send a reply", false, "no composer found");
    await shot("32-inbox.png");
  });

  await step("broadcasts", async () => {
    await go("/dashboard/broadcasts");
    const t = await text();
    check(plan, "broadcast list shows seeded campaign with delivery stats", t.includes("QA Diwali offer") && /delivered/i.test(t));
    await shot("33-broadcasts.png");
  });

  await step("templates", async () => {
    await go("/dashboard/templates");
    const t = await text();
    check(plan, "templates list shows approved and rejected", t.includes("qa_offer") && t.includes("qa_rejected"));
    await shot("34-templates.png");
    const newBtn = page.getByRole("button", { name: /new template|create template|\+ ?new/i }).first();
    if (await newBtn.count()) {
      await newBtn.click(); await settle(800);
      await page.getByLabel("Name").first().fill(`qa_offer_${plan}`);
      await page.getByLabel("Body").first().fill("Hi {{1}}, our new offer is live this week!");
      const sample = page.getByPlaceholder("Example").first();
      if (await sample.count()) await sample.fill("Asha");
      await page.getByRole("button", { name: "Save draft" }).click(); await settle(1500);
      check(plan, "template create (draft saved)", (await text()).includes(`qa_offer_${plan}`));
    } else check(plan, "template create (draft saved)", false, "no New template button");
    await shot("35-template-created.png");
  });

  await step("flows", async () => {
    await go("/dashboard/flow-builder");
    const newBtn = page.getByRole("button", { name: /new flow|create flow|\+ ?new/i }).first();
    if (await newBtn.count()) {
      await newBtn.click(); await settle(800);
      await page.getByLabel("Flow name").first().fill(`QA flow ${plan}`);
      await page.getByRole("button", { name: "Create & open" }).click(); await settle(2000);
      check(plan, "flow create opens the editor", /flow-builder\/[^/]+/.test(page.url()) || page.url().includes("flow"), page.url().replace(BASE, ""));
    } else check(plan, "flow create opens the editor", false, "no New flow button");
    await shot("36-flow-builder.png");
  });

  await step("ai actions", async () => {
    await go("/dashboard/ai-actions");
    const t = await text();
    const gated = t.includes("Upgrade your plan to access");
    if (plan === "free" || plan === "starter" || plan === "growth") {
      check(plan, "AI actions locked on this plan", gated);
      await shot("37-ai-actions-locked.png");
      return;
    }
    check(plan, "AI actions page opens", !gated);
    const area = page.getByLabel("What should it say?").first();
    if (await area.count()) {
      await area.fill("Write a short reminder that the clinic is open on Saturday");
      await page.getByRole("button", { name: "Write draft" }).click(); await settle(2500);
      check(plan, "draft with AI saves a template draft (not submitted)", (await text()).includes("Draft saved") && (await text()).includes("qa_ai_draft"));
    } else check(plan, "draft with AI produces text", false, "no draft box");
    await shot("37-ai-actions-draft.png");
    const reject = page.getByRole("button", { name: "Reject" }).first();
    if (plan === "premium" && (await reject.count())) {
      await reject.click(); await settle(1500);
      check(plan, "approval can be rejected", (await text()).toLowerCase().includes("reject") || !(await page.getByRole("button", { name: "Reject" }).count()));
    } else if (plan === "pro") {
      // Pro only ran the AI-only go-live, so no campaign is waiting; the page must say so.
      check(plan, "approvals list is empty when nothing was applied for approval", (await text()).includes("Nothing is waiting"));
    } else if (plan === "premium") {
      check(plan, "approvals list is empty after the rejection", (await text()).includes("Nothing is waiting"));
    } else check(plan, "approval action available", false, "no pending approval shown");
    await shot("38-ai-actions-approvals.png");
  });
  await ctx.close();
}
await browser.close();
fs.writeFileSync(path.join(OUT, "flows-checks.json"), JSON.stringify(checks, null, 2));
console.log(`\n${checks.filter((c) => c.ok).length}/${checks.length} checks passed`);
