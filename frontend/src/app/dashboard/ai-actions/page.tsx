"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Bot } from "lucide-react";
import { Alert, Badge, Button, Card, Field, Page, PageHeader, Select, Spinner, useUi } from "@/components/ui/kit";
import { aiActions, autopilot, errorMessage, onboarding, type AiLogRow, type AiPending, type AiResult, type AutopilotSettings, type OnboardingItem } from "@/lib/api";
import { useWorkspace } from "@/components/dashboard/WorkspaceContext";
import { useHasFeature } from "@/components/dashboard/UpgradeGate";
import { ReviewsCard } from "@/components/dashboard/ReviewsCard";
import { CONTACTS_WAIT_TEXT, contactsWaitLink, waitingForContacts } from "@/lib/onboardingWait";

const TEXT_AREA = "w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-[13.5px] text-white placeholder:text-white/35 focus:outline-none focus:ring-1 focus:ring-white/30";

const TOOL_LABEL: Record<string, string> = {
  submit_template: "Submit template to Meta",
  send_broadcast: "Send campaign",
  draft_template: "Draft template",
};

function when(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString() : "";
}

export default function AiActionsPage() {
  const { toast } = useUi();
  const { role } = useWorkspace();
  const manager = role === "owner" || role === "admin";
  const [settings, setSettings] = useState<AutopilotSettings | null>(null);
  const [pending, setPending] = useState<AiPending[] | null>(null);
  const [log, setLog] = useState<AiLogRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const hasPlaybooks = useHasFeature("playbooks");
  const [waitingCampaigns, setWaitingCampaigns] = useState<OnboardingItem[]>([]);

  const [goal, setGoal] = useState("");
  const [language, setLanguage] = useState<"en" | "hi" | "hinglish">("hinglish");
  const [categoryHint, setCategoryHint] = useState<"" | "MARKETING" | "UTILITY">("");
  const [draft, setDraft] = useState<AiResult | null>(null);
  const [drafting, setDrafting] = useState(false);

  const load = useCallback(async () => {
    try {
      const [p, l] = await Promise.all([aiActions.pending(), aiActions.log()]);
      setPending(p.items);
      setLog(l.items);
      if (manager) setSettings(await autopilot.settings());
      // Only read onboarding when the plan has it (no gated call otherwise). Shows campaigns waiting for contacts.
      if (manager && hasPlaybooks) {
        const current = await onboarding.current();
        setWaitingCampaigns((current.run?.items ?? []).filter(waitingForContacts));
      }
    } catch (e) {
      setErr(errorMessage(e, "Could not load AI actions."));
    }
  }, [manager, hasPlaybooks]);

  useEffect(() => { void load(); }, [load]);

  async function decide(id: string, approve: boolean) {
    setBusy(id);
    try {
      const r = approve ? await aiActions.approve(id) : await aiActions.reject(id);
      toast(r.message ?? (approve ? "Done." : "Rejected."), r.ok ? "success" : "error");
      await load();
    } catch (e) {
      toast(errorMessage(e, "That did not work."), "error");
    } finally {
      setBusy(null);
    }
  }

  async function saveMode(mode: "ask" | "auto") {
    try {
      await autopilot.save(mode);
      setSettings((s) => (s ? { ...s, mode } : s));
      toast(mode === "auto" ? "Fixes will be sent to Meta automatically." : "Fixes will wait for your approval.", "success");
    } catch (e) {
      toast(errorMessage(e, "Could not save."), "error");
    }
  }

  async function writeDraft() {
    setDrafting(true);
    setDraft(null);
    try {
      const r = await autopilot.draft({ goal, language, category_hint: categoryHint || undefined });
      setDraft(r);
      if (r.ok) toast("Draft saved. Review it in Templates before submitting.", "success");
      await load();
    } catch (e) {
      setDraft({ ok: false, status: "error", message: errorMessage(e, "The draft did not work."), error_code: null, data: {}, approval_id: null });
    } finally {
      setDrafting(false);
    }
  }

  const d = draft?.ok ? (draft.data as Record<string, unknown>) : null;

  return (
    <Page>
      <PageHeader icon={<Bot size={20} />} title="AI actions" subtitle="Drafts the AI wrote, changes waiting for your approval, and what the AI has done." />
      <ReviewsCard />
      {err && <Alert tone="red">{err}</Alert>}

      {waitingCampaigns.length > 0 && (
        <Card className="mb-6">
          <h3 className="mb-1 text-[14.5px] font-semibold text-white">First campaign on hold</h3>
          {waitingCampaigns.map((item) => (
            <p key={item.id} className="text-[13px] text-white/65">
              {String(item.payload.name ?? "First campaign")}: {CONTACTS_WAIT_TEXT}. <Link href={contactsWaitLink(item).href} className="underline">{contactsWaitLink(item).label}</Link>
            </p>
          ))}
        </Card>
      )}

      {manager && settings && (
        <Card className="mb-6">
          <h3 className="mb-1 text-[14.5px] font-semibold text-white">When a template is rejected by Meta</h3>
          <p className="mb-4 text-[13px] text-white/55">
            The AI can rewrite a rejected template, keeping its purpose. It tries at most {settings.max_attempts_per_template} times per template and {settings.max_per_day} times a day.
          </p>
          <div className="flex flex-wrap items-center gap-3">
            <Button variant={settings.mode === "ask" ? "primary" : "ghost"} onClick={() => saveMode("ask")}>Ask me first</Button>
            <Button variant={settings.mode === "auto" ? "primary" : "ghost"} onClick={() => saveMode("auto")}>Send fixes automatically</Button>
            <span className="text-[12.5px] text-white/45">{settings.used_today} fix{settings.used_today === 1 ? "" : "es"} started today</span>
          </div>
        </Card>
      )}

      <Card className="mb-6">
        <h3 className="mb-1 text-[14.5px] font-semibold text-white">Write a template with AI</h3>
        <p className="mb-4 text-[13px] text-white/55">Describe the message. The draft is checked against Meta&apos;s rules and saved as a draft. Nothing is submitted or sent.</p>
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="What should it say?" className="sm:col-span-3">
            <textarea className={TEXT_AREA} rows={3} maxLength={900} value={goal} onChange={(e) => setGoal(e.target.value)}
              placeholder="e.g. Tell a customer their order has shipped and when it arrives" />
          </Field>
          <Field label="Language">
            <Select value={language} onChange={(e) => setLanguage(e.target.value as "en" | "hi" | "hinglish")}>
              <option value="hinglish">Hinglish</option>
              <option value="en">English</option>
              <option value="hi">Hindi</option>
            </Select>
          </Field>
          <Field label="Category" hint="Leave on automatic to let the AI choose.">
            <Select value={categoryHint} onChange={(e) => setCategoryHint(e.target.value as "" | "MARKETING" | "UTILITY")}>
              <option value="">Automatic</option>
              <option value="UTILITY">Utility (updates)</option>
              <option value="MARKETING">Marketing (offers)</option>
            </Select>
          </Field>
          <div className="flex items-end">
            <Button onClick={writeDraft} loading={drafting} disabled={goal.trim().length < 5}>Write draft</Button>
          </div>
        </div>
        {draft && !draft.ok && <div className="mt-4"><Alert tone="red">{draft.message}</Alert></div>}
        {d && (
          <div className="mt-4 rounded-lg border border-white/10 bg-white/[0.03] p-4">
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <span className="text-[13.5px] font-semibold text-white">{String(d.name)}</span>
              <Badge>{String(d.category)}</Badge>
              <Badge tone="yellow">Draft</Badge>
            </div>
            <p className="whitespace-pre-wrap text-[13.5px] text-white/80">{String(d.body)}</p>
            {Boolean(d.footer) && <p className="mt-2 text-[12px] text-white/45">{String(d.footer)}</p>}
          </div>
        )}
      </Card>

      <Card className="mb-6">
        <h3 className="mb-3 text-[14.5px] font-semibold text-white">Waiting for your approval</h3>
        {pending === null ? <Spinner /> : pending.length === 0 ? (
          <p className="text-[13px] text-white/50">Nothing is waiting. Approvals appear here before anything is sent to customers or to Meta.</p>
        ) : (
          <ul className="divide-y divide-white/10">
            {pending.map((p) => (
              <li key={p.id} className="flex flex-wrap items-center gap-3 py-3">
                <div className="min-w-0 flex-1">
                  <div className="text-[13px] text-white">{p.summary}</div>
                  <div className="text-[12px] text-white/45">
                    {TOOL_LABEL[p.tool] ?? p.tool}{p.estimated_cost ? ` · ${p.estimated_cost}` : ""} · expires {when(p.expires_at)}
                  </div>
                </div>
                {manager ? (
                  <>
                    <Button size="sm" loading={busy === p.id} onClick={() => decide(p.id, true)}>Approve</Button>
                    <Button size="sm" variant="ghost" disabled={busy === p.id} onClick={() => decide(p.id, false)}>Reject</Button>
                  </>
                ) : <Badge>Managers approve</Badge>}
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card>
        <h3 className="mb-3 text-[14.5px] font-semibold text-white">Recent activity</h3>
        {log === null ? <Spinner /> : log.length === 0 ? (
          <p className="text-[13px] text-white/50">No AI actions yet.</p>
        ) : (
          <ul className="divide-y divide-white/10">
            {log.slice(0, 50).map((row) => (
              <li key={row.id} className="flex flex-wrap items-center gap-2 py-2.5 text-[13px]">
                <span className="text-white/85">{TOOL_LABEL[row.tool] ?? row.tool}</span>
                <Badge tone={row.status === "ok" ? "green" : row.status === "error" ? "red" : "yellow"}>{row.status.replace("_", " ")}</Badge>
                {row.error_code && <span className="text-[12px] text-white/45">{row.error_code}</span>}
                <span className="ml-auto text-[12px] text-white/40">{row.actor_type === "ai" ? "AI" : row.actor_type === "system" ? "System" : "You"} · {when(row.created_at)}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </Page>
  );
}
