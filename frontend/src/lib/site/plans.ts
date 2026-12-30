/**
 * Public plan catalogue — the fallback the marketing site shows if the live price list (`GET /api/public/plans`, see livePlans.ts) can't be
 * reached. Keep in step with backend/app/services/plan_catalog.py; the platform admin edits the live values in the admin console.
 * Prices are rupees per month, before 18% GST, for each billing period.
 *
 * Commercial model: the free trial is the whole product with tiny outbound-messaging limits and a few advanced features locked. The four
 * paid plans (Starter, Pro, Premium, Premium Plus) differ in volume and in how many advanced features they include.
 */

export type PlanId = "starter" | "growth" | "pro" | "premium";
export type Period = "monthly" | "yearly";

export const PERIODS: { id: Period; label: string; months: number }[] = [
  { id: "monthly", label: "Monthly", months: 1 },
  { id: "yearly", label: "Yearly", months: 12 },
];

export const GST_PERCENT = 18;
export const TRIAL_DAYS = 14;

export type Limit = number | "Unlimited";
export type Limits = { numbers: Limit; seats: Limit; contacts: Limit; campaign: Limit; flows: Limit; ai: Limit; knowledge: Limit };

export type PlanInfo = {
  id: PlanId;
  name: string;
  /** Who it's for — the line under the plan name. */
  audience: string;
  perMonth: Record<Period, number> | null;
  highlight?: boolean;
  limits: Limits;
};

export type FeatureKey = "ai_agent" | "conversation_analytics" | "campaign_reports" | "sales_reports" | "assignment_rules" | "api_access" | "integrations"
  | "copilot" | "template_autopilot" | "revenue_autopilot" | "roi_dashboard" | "owner_briefing" | "playbooks" | "outcome_billing"
  | "voice_notes" | "review_engine" | "ai_coach";

/** Pro/Premium features. Locked unless the workspace's plan explicitly turns them on (a missing key counts as locked). */
export const PRO_PREMIUM_FEATURES: readonly FeatureKey[] = ["copilot", "template_autopilot", "revenue_autopilot", "roi_dashboard", "owner_briefing", "playbooks", "outcome_billing", "voice_notes", "review_engine", "ai_coach"];
export const isProPremiumFeature = (key: FeatureKey) => (PRO_PREMIUM_FEATURES as readonly string[]).includes(key);

/** The lowest plan that includes each Pro/Premium feature, shown as the label on its nav item. Mirrors app/services/plan_catalog.py:
 *  the backend "pro" plan is named Premium and "premium" is Premium Plus. Starter and Pro switch all of these off. */
export type TierLabel = "Pro" | "Premium" | "Premium Plus";
export const FEATURE_TIER_LABEL: Partial<Record<FeatureKey, TierLabel>> = {
  copilot: "Premium", template_autopilot: "Premium", owner_briefing: "Premium", roi_dashboard: "Premium", playbooks: "Premium",
  voice_notes: "Premium", review_engine: "Premium", ai_coach: "Premium",
  revenue_autopilot: "Premium Plus", outcome_billing: "Premium Plus",
};

/** What the free trial can and can't do (mirrors the trial row in the database). */
export type TrialInfo = { days: number; limits: Limits; features: Record<FeatureKey, boolean> };

export const FEATURE_LABELS: Record<FeatureKey, { label: string; blurb: string }> = {
  ai_agent: { label: "AI agent", blurb: "Answers customers automatically from your knowledge base." },
  conversation_analytics: { label: "Conversation analytics", blurb: "Response times, volumes and agent performance." },
  campaign_reports: { label: "Campaign reports", blurb: "Delivery, read and reply reports for every broadcast." },
  sales_reports: { label: "Sales reports", blurb: "Pipeline, win-rate and revenue reports." },
  assignment_rules: { label: "Auto-assignment rules", blurb: "Route new chats to the right teammate automatically." },
  api_access: { label: "API keys & webhooks", blurb: "Send messages and receive events from your own systems." },
  integrations: { label: "App integrations", blurb: "Shopify, WooCommerce, Razorpay and other event triggers." },
  copilot: { label: "AI copilot", blurb: "Ask in plain language to run campaigns, templates and settings." },
  template_autopilot: { label: "Template autopilot", blurb: "AI drafts, submits and fixes rejected templates." },
  revenue_autopilot: { label: "Revenue autopilot", blurb: "Automatic payment reminders, follow-ups and win-back." },
  roi_dashboard: { label: "ROI dashboard", blurb: "Revenue attributed to TalkForGrow and the lead-to-paid funnel." },
  owner_briefing: { label: "Owner briefing", blurb: "A daily summary of your business on WhatsApp." },
  playbooks: { label: "Industry playbooks", blurb: "One-click setup for your industry." },
  outcome_billing: { label: "Outcome billing", blurb: "Pay per result instead of a flat monthly fee." },
  voice_notes: { label: "Voice notes", blurb: "Listens to customer voice notes and lets the AI answer them." },
  review_engine: { label: "Review engine", blurb: "Asks happy customers for a Google review and collects private feedback." },
  ai_coach: { label: "AI coach", blurb: "A weekly report of what customers ask that your AI could not answer." },
};

export const PLANS: PlanInfo[] = [
  {
    id: "starter",
    name: "Starter",
    audience: "Everything a small team needs to start on WhatsApp: shared inbox, broadcasts, chatbots and an AI agent.",
    perMonth: { monthly: 799, yearly: 639 },
    limits: { numbers: 1, seats: 3, contacts: 2000, campaign: 2000, flows: 5, ai: 500, knowledge: 3 },
  },
  {
    id: "growth",
    name: "Pro",
    audience: "For growing teams running campaigns and automation every day. More numbers, seats and contacts.",
    perMonth: { monthly: 1299, yearly: 1039 },
    highlight: true,
    limits: { numbers: 3, seats: 8, contacts: 10000, campaign: 10000, flows: 20, ai: 2000, knowledge: 10 },
  },
  {
    id: "pro",
    name: "Premium",
    audience: "Your AI business assistant. Set up in 5 minutes from your own chats, write and fix templates with AI, get a daily WhatsApp briefing and see the ₹ TalkForGrow brings in.",
    perMonth: { monthly: 2999, yearly: 2399 },
    limits: { numbers: 5, seats: 15, contacts: 25000, campaign: 25000, flows: 50, ai: 5000, knowledge: 25 },
  },
  {
    id: "premium",
    name: "Premium Plus",
    audience: "Your AI revenue manager. Everything in Premium, plus automatic payment recovery, lead follow-ups and win-back campaigns.",
    perMonth: { monthly: 4999, yearly: 3999 },
    limits: { numbers: 10, seats: 30, contacts: 100000, campaign: 100000, flows: 150, ai: 15000, knowledge: 60 },
  },
];

export const TRIAL: TrialInfo = {
  days: TRIAL_DAYS,
  limits: { numbers: 1, seats: 3, contacts: 1000, campaign: 20, flows: 5, ai: 200, knowledge: 2 },
  features: { ai_agent: true, conversation_analytics: false, campaign_reports: false, sales_reports: false, assignment_rules: false, api_access: false, integrations: false,
    copilot: false, template_autopilot: false, revenue_autopilot: false, roi_dashboard: false, owner_briefing: false, playbooks: false, outcome_billing: false,
    voice_notes: false, review_engine: false, ai_coach: false },
};

/** Included in every plan, from Starter to Premium Plus, whatever the volume. */
export const EVERY_PLAN = [
  "Shared team inbox with assignment",
  "Auto-replies, chat flows & templates",
  "Broadcasts, segments & website widget",
  "AI agent with human hand-over",
  "Sales pipeline & Razorpay payment links",
  "Analytics, campaign & sales reports",
  "API keys, webhooks & app integrations",
];

/** Shown with a "Coming soon" badge on the plan that includes them. They are not switched on yet. */
export const COMING_SOON: FeatureKey[] = ["outcome_billing"];

export const ENTERPRISE_EXTRAS = ["Custom limits & invoicing", "Guided onboarding & migration", "Security review & DPA", "Named account manager"];

export const inr = (n: number) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n);

export const fmtLimit = (v: Limit) => (v === "Unlimited" ? "Unlimited" : v.toLocaleString("en-IN"));

export const monthsOf = (period: Period) => PERIODS.find((p) => p.id === period)!.months;

/** Percentage saved per month by paying for `period` up front, rounded. */
export const savingPercent = (p: PlanInfo, period: Period) => (p.perMonth && period !== "monthly" && p.perMonth.monthly ? Math.round((1 - p.perMonth[period] / p.perMonth.monthly) * 100) : 0);

/** "About ₹27 a day" — the small-number framing that makes a monthly price feel light. */
export const perDay = (perMonth: number) => Math.round(perMonth / 30);

/** The headline limits as short bullets, generated from the (possibly admin-edited) numbers. */
export function limitBullets(l: Limits): string[] {
  const n = (v: Limit) => fmtLimit(v);
  return [
    `${n(l.numbers)} WhatsApp number${l.numbers === 1 ? "" : "s"}`,
    `${n(l.seats)} team member${l.seats === 1 ? "" : "s"}`,
    `${n(l.contacts)} contacts`,
    `${n(l.campaign)} campaign recipients / month`,
    `${n(l.flows)} automation flows`,
    `${n(l.ai)} AI replies / month`,
  ];
}
