"use client";

import { useCallback, useEffect, useState } from "react";
import { Sparkles } from "lucide-react";
import { Alert, Badge, Button, Card, Field, Page, PageHeader, Select, Spinner, Toggle, useUi } from "@/components/ui/kit";
import Link from "next/link";
import { ai, errorMessage, onboarding, type GoLiveSummary, type OnboardingCurrent, type OnboardingItem, type OnboardingRun } from "@/lib/api";
import { CONTACTS_WAIT_TEXT, contactsWaitLink, waitingForContacts } from "@/lib/onboardingWait";
import { useWorkspace } from "@/components/dashboard/WorkspaceContext";

const TEXT = "w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-[13.5px] text-white placeholder:text-white/35 focus:outline-none focus:ring-1 focus:ring-white/30";
const GROUPS: [OnboardingItem["type"], string][] = [
  ["agent_settings", "AI agent"], ["faq", "FAQs"], ["faq_retry", "FAQ drafts"], ["price", "Prices"], ["policy", "Policies"],
  ["template", "Message templates"], ["automation", "Automations"], ["segment", "Audiences"], ["first_campaign", "First campaign"],
];
const ANSWERS: [string, string][] = [
  ["services", "What do you sell or offer?"], ["hours", "Opening hours and location"], ["policy", "Refund or cancellation policy"],
  ["offers", "Current offers"], ["prices", "Main prices (if no price list)"],
];

function badge(item: OnboardingItem) {
  if (item.status === "wont_fit") return <Badge tone="gray">Won&apos;t fit your plan</Badge>;
  if (waitingForContacts(item)) return <Badge tone="gray">Waiting for contacts</Badge>;
  if (item.status === "applied") return <Badge tone="green">Applied</Badge>;
  if (item.status === "disabled") return <Badge tone="gray">Off</Badge>;
  if (item.status === "needs_review") return <Badge tone="yellow">Needs review</Badge>;
  if (item.status === "waiting") return <Badge tone="gray">Waiting for Meta approval</Badge>;
  return <Badge tone="green">Ready</Badge>;
}

export default function OnboardingPage() {
  const { toast, confirm } = useUi();
  const { role } = useWorkspace();
  const manager = role === "owner" || role === "admin";
  const [data, setData] = useState<OnboardingCurrent | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [summary, setSummary] = useState<GoLiveSummary | null>(null);
  const [consent, setConsent] = useState(false);
  const [website, setWebsite] = useState("");
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [industry, setIndustry] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [instructions, setInstructions] = useState<Record<string, string>>({});
  const [intro, setIntro] = useState(false);

  useEffect(() => { setIntro(new URLSearchParams(window.location.search).get("intro") === "1"); }, []);

  const load = useCallback(async () => {
    try {
      setData(await onboarding.current());
      setErr(null);
    } catch (e) {
      setErr(errorMessage(e, "Could not load setup."));
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  async function run(label: string, fn: () => Promise<unknown>, okText?: string) {
    setBusy(label);
    try {
      await fn();
      if (okText) toast(okText, "success");
      await load();
    } catch (e) {
      toast(errorMessage(e, "That did not work."), "error");
    } finally {
      setBusy(null);
    }
  }

  async function start() {
    const upload = file ? { filename: file.name, content_base64: await toBase64(file) } : undefined;
    await run("start", () => onboarding.start({
      consent_chat_history: consent, website_url: website || undefined, answers, industry: industry || undefined, upload,
    }), "Setup started. Drafts will appear here.");
  }

  async function goLive(scope: "all" | "agent_only") {
    const run_ = data?.run;
    if (!run_) return;
    const ok = await confirm({ title: scope === "all" ? "Apply everything?" : "Turn on the AI agent only?",
      body: "Items are applied through your workspace's normal checks. Campaigns are never sent without your approval." });
    if (!ok) return;
    setBusy("golive");
    try {
      setSummary(await onboarding.goLive(run_.id, scope));
      toast("Applied. See the summary below.", "success");
      await load();
    } catch (e) {
      toast(errorMessage(e, "Go-live did not work."), "error");
    } finally {
      setBusy(null);
    }
  }

  if (err) return <Page><PageHeader icon={<Sparkles size={20} />} title="Set up with AI" subtitle="Drafts your AI agent, FAQs and templates from your business." /><Alert tone="red">{err}</Alert></Page>;
  if (!data) return <Page><Spinner /></Page>;

  const run_: OnboardingRun | null = data.run;
  const industries = data.industries ?? [];
  const items = run_?.items ?? [];
  const blocked = run_?.blocked_by_review ?? 0;
  // Price and policy items must be reviewed only before "Apply everything"; the AI-only go-live is allowed (the server enforces the same rule).
  const canGoLive = !!run_ && run_.status === "ready" && run_.industry_confirmed && manager;
  const canApplyAll = canGoLive && blocked === 0;

  return (
    <Page>
      <PageHeader icon={<Sparkles size={20} />} title="Set up with AI" subtitle="Review the drafts, then turn them on. Nothing reaches customers without your approval." />
      {intro && <Alert tone="blue">Your WhatsApp number is connected. Let&apos;s set up your AI agent: answer a few questions, review the drafts, then turn them on. Nothing reaches customers without your approval.</Alert>}
      {!manager && <Alert tone="yellow">Only the workspace owner or an admin can change setup.</Alert>}

      {!run_ && manager && (
        <Card>
          <div className="space-y-4">
            <label className="flex items-start gap-2 text-[13.5px] text-white/80">
              <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} className="mt-1" />
              Allow the AI to read my past WhatsApp chats to learn my business (last 180 days, phone numbers and names removed).
            </label>
            <Field label="Website (optional)" hint="Your public home page. Login pages are refused.">
              <input className={TEXT} value={website} onChange={(e) => setWebsite(e.target.value)} placeholder="https://yourbusiness.com" />
            </Field>
            {ANSWERS.map(([key, label]) => (
              <Field key={key} label={label}>
                <textarea className={TEXT} rows={2} maxLength={600} value={answers[key] ?? ""} onChange={(e) => setAnswers({ ...answers, [key]: e.target.value })} />
              </Field>
            ))}
            <Field label="Price list (optional, CSV)" hint="Columns: item, price. PDF: text only, up to 10 pages and 2 MB.">
              <input type="file" accept=".csv,.pdf" onChange={(e) => setFile(e.target.files?.[0] ?? null)} className="text-[13px] text-white/70" />
            </Field>
            <Field label="Industry (optional, AI suggests one)">
              <Select value={industry} onChange={(e) => setIndustry(e.target.value)}>
                <option value="">Let the AI suggest</option>
                {industries.map((i) => <option key={i.key} value={i.key}>{i.title}</option>)}
              </Select>
            </Field>
            <Button onClick={start} loading={busy === "start"}>Start setup</Button>
          </div>
        </Card>
      )}

      {run_ && (
        <div className="mt-6 space-y-5">
          <Card>
            <div className="flex flex-wrap items-center gap-3 text-[13.5px] text-white/80">
              <span>Status: <strong className="text-white">{run_.status}</strong></span>
              <span>Progress: {run_.progress}%</span>
              <span>AI calls: {run_.ai_calls_used} of {run_.ai_calls_cap}</span>
              {run_.status === "failed" && manager && <Button size="sm" variant="soft" onClick={() => run("retry", () => onboarding.retry(run_.id))}>Retry</Button>}
            </div>
            {run_.error && <Alert tone="red">{run_.error}</Alert>}
            {run_.warnings.map((w) => <Alert key={w} tone="yellow">{w}</Alert>)}
            {run_.status !== "ready" && run_.status !== "failed" && <p className="mt-2 text-[13px] text-white/60">Drafting in the background. Refresh in a moment.</p>}
            <div className="mt-3 flex flex-wrap items-end gap-2">
              <Field label={`Industry: ${run_.industry_confirmed ? "confirmed" : "please confirm"}`} hint={run_.industry_suggested ? `AI suggested: ${run_.industry_suggested}` : undefined}>
                <Select value={run_.industry ?? ""} onChange={(e) => e.target.value && run("industry", () => onboarding.confirmIndustry(run_.id, e.target.value), "Industry saved. Drafts are updating.")}>
                  <option value="">Choose</option>
                  {industries.map((i) => <option key={i.key} value={i.key}>{i.title}</option>)}
                </Select>
              </Field>
              <Button variant="ghost" onClick={load}>Refresh</Button>
            </div>
            {manager && (
              <div className="mt-3 space-y-2">
                <label className="flex items-center gap-2 text-[13.5px] text-white/80">
                  <Toggle checked={!!data?.health_business} onChange={(v) => run("health", () => ai.setHealthBusiness(v), v ? "Health business on. Health guards apply." : "Health business off.")} label="Health business" />
                  Health business (clinic, dental or medical)
                </label>
                {data?.health_business && (
                  <Alert tone="yellow">Prescription medicines can&apos;t be sold on WhatsApp. Medicine items are blocked from catalog and payment-link sends.</Alert>
                )}
              </div>
            )}
          </Card>

          {GROUPS.map(([type, title]) => {
            const group = items.filter((i) => i.type === type);
            if (group.length === 0) return null;
            return (
              <section key={type}>
                <h2 className="mb-2 text-[15px] font-semibold text-white">{title}</h2>
                <div className="grid gap-3 md:grid-cols-2">
                  {group.map((item) => {
                    if (item.type === "faq_retry") {
                      // O5: one card instead of FAQ rows with empty answers. Retry is the only action; it respects the AI call cap.
                      const topics = (item.payload.topics as string[] | undefined) ?? [];
                      return (
                        <Card key={item.id}>
                          <div className="flex items-start justify-between gap-2">
                            <div className="text-[14px] font-medium text-white">AI couldn&apos;t draft your FAQs</div>
                            {badge(item)}
                          </div>
                          <p className="mt-1 text-[12.5px] text-white/55">{item.why}</p>
                          <p className="mt-2 text-[12.5px] text-white/70">Topics: {topics.join(", ")}</p>
                          {manager && item.status !== "disabled" && (
                            <div className="mt-3"><Button size="sm" variant="soft" loading={busy === "retry-faq"} onClick={() => run("retry-faq", () => onboarding.retryFaqs(item.id), "Retrying the FAQ drafts")}>Retry</Button></div>
                          )}
                        </Card>
                      );
                    }
                    const label = String(item.payload.name ?? item.payload.topic ?? item.type);
                    const editable = item.type === "faq" || item.type === "price" || item.type === "policy";
                    const text = String(item.payload.answer ?? item.payload.text ?? "");
                    return (
                      <Card key={item.id}>
                        <div className="flex items-start justify-between gap-2">
                          <div className="text-[14px] font-medium text-white">{label.replace(/_/g, " ")}</div>
                          {badge(item)}
                        </div>
                        <p className="mt-1 text-[12.5px] text-white/55">{item.why}</p>
                        {waitingForContacts(item) && (
                          <p className="mt-2 text-[12.5px] text-white/70">{CONTACTS_WAIT_TEXT}. <Link href={contactsWaitLink(item).href} className="underline">{contactsWaitLink(item).label}</Link></p>
                        )}
                        {editable && (
                          <textarea className={`${TEXT} mt-2`} rows={2} defaultValue={text} disabled={!manager || item.status === "applied"}
                            onBlur={(e) => e.target.value !== text && run("edit", () => onboarding.edit(item.id, item.type === "faq" ? { answer: e.target.value } : { text: e.target.value }))} />
                        )}
                        {item.proposed && (
                          <div className="mt-2 rounded-lg border border-amber-300/40 bg-amber-300/10 p-2 text-[12.5px] text-amber-100">
                            Proposed: {JSON.stringify(item.proposed)}
                            <div className="mt-2 flex gap-2">
                              <Button size="sm" onClick={() => run("accept", () => onboarding.accept(item.id))}>Accept</Button>
                              <Button size="sm" variant="ghost" onClick={() => run("discard", () => onboarding.discard(item.id))}>Discard</Button>
                            </div>
                          </div>
                        )}
                        {manager && item.status !== "applied" && (
                          <div className="mt-3 space-y-2">
                            <input className={TEXT} placeholder="Tell the AI what to change" value={instructions[item.id] ?? ""}
                              onChange={(e) => setInstructions({ ...instructions, [item.id]: e.target.value })} />
                            <div className="flex flex-wrap gap-2">
                              <Button size="sm" variant="soft" disabled={!instructions[item.id]} onClick={() => run("propose", () => onboarding.propose(item.id, instructions[item.id]))}>Ask AI</Button>
                              <Button size="sm" variant="ghost" onClick={() => run("regen", () => onboarding.regenerate(item.id))}>Regenerate</Button>
                              {item.status === "disabled"
                                ? <Button size="sm" variant="ghost" onClick={() => run("on", () => onboarding.setStatus(item.id, "ready"))}>Turn back on</Button>
                                : <Button size="sm" variant="ghost" onClick={() => run("off", () => onboarding.setStatus(item.id, "disabled"))}>Turn off</Button>}
                            </div>
                          </div>
                        )}
                      </Card>
                    );
                  })}
                </div>
              </section>
            );
          })}

          {manager && (
            <Card>
              {blocked > 0 && <Alert tone="yellow">Review {blocked} price or policy item(s) before you apply everything.</Alert>}
              <div className="flex flex-wrap gap-2">
                <Button variant="soft" disabled={!canGoLive} loading={busy === "golive"} onClick={() => goLive("agent_only")}>Turn on AI agent only</Button>
                <Button disabled={!canApplyAll} loading={busy === "golive"} onClick={() => goLive("all")}>Apply everything</Button>
              </div>
              {summary && (
                <div className="mt-3 space-y-1 text-[13px] text-white/75">
                  <div>Applied: {summary.applied.length}</div>
                  {summary.faqs_left_for_review > 0 && <div>{summary.faqs_left_for_review} FAQs left for review</div>}
                  {summary.pending_approvals.length > 0 && <div>Waiting for your approval: {summary.pending_approvals.join(", ")}</div>}
                  {summary.waiting.map((w) => <div key={w}>{w}</div>)}
                  {summary.skipped.map((w) => <div key={w}>{w}</div>)}
                  {summary.failed.map((w) => <Alert key={w} tone="red">{w}</Alert>)}
                </div>
              )}
            </Card>
          )}
        </div>
      )}
    </Page>
  );
}

function toBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1] ?? "");
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}
