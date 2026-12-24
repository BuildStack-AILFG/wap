"use client";

import { useCallback, useEffect, useState } from "react";
import { Zap } from "lucide-react";
import { Alert, Badge, Button, Card, Field, Input, Page, PageHeader, Select, Spinner, Stat, Toggle, useUi } from "@/components/ui/kit";
import { errorMessage, revenueAutopilot, type AutopilotPlayKey, type RevenueOverview, type RevenuePlay, type RevenuePreview } from "@/lib/api";
import { fmtMoney, fromMinor, toMinor } from "@/lib/money";
import { useWorkspace } from "@/components/dashboard/WorkspaceContext";

/** Skip reasons from the engine, in words the owner can act on. */
const REASON: Record<string, string> = {
  opted_out: "opted out",
  no_opt_in: "no WhatsApp opt-in",
  contact_gap: "messaged in the last 72 hours",
  reminder_limit: "reminder limit reached",
  reminder_spacing: "reminded too recently",
  cycle_already_sent: "already reminded this cycle",
  frequency_cap: "contact limit reached",
  daily_cap: "daily cap reached",
  monthly_budget: "monthly budget reached",
  no_template: "no template chosen",
  template_not_approved: "template not approved",
  template_category: "template is the wrong category",
  no_connected_number: "no connected number",
  window_closed: "24-hour window closed",
  ai_unavailable: "AI not set up",
  ai_handoff: "AI passed it to your team",
  stop_received: "customer said STOP",
  quiet_hours: "outside quiet hours",
  meta_error: "Meta returned an error",
  waiting_for_window_close: "waiting for the 24-hour window to close",
};

const OUTCOME: Record<string, string> = { sent: "Sent", queued: "Queued", skipped: "Skipped", failed: "Failed", delivered: "Delivered", read: "Read", replied: "Replied", paid: "Paid" };

const PLAY_HINT: Record<AutopilotPlayKey, string> = {
  payment_recovery: "Reminds customers about unpaid payment links.",
  lead_followup: "Follows up with leads who went quiet after a reply.",
  win_back: "Invites back past customers who have been quiet for a while.",
  renewal_reminder: "Reminds customers before a renewal date.",
};

const TONE: Record<string, "green" | "yellow" | "red" | "gray"> = {
  Active: "green",
  Paused: "yellow",
  "Needs re-approval": "yellow",
  "Waiting for first-batch review": "yellow",
  Revoked: "red",
  "Not approved": "gray",
  Off: "gray",
};

function toneFor(label: string): "green" | "yellow" | "red" | "gray" {
  if (label.startsWith("Blocked")) return "red";
  return TONE[label] ?? "gray";
}

function when(iso: string): string {
  return new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

export default function RevenueAutopilotPage() {
  const { toast, confirm } = useUi();
  const { role } = useWorkspace();
  const manager = role === "owner" || role === "admin";
  const [data, setData] = useState<RevenueOverview | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [previews, setPreviews] = useState<Partial<Record<AutopilotPlayKey, RevenuePreview>>>({});

  const [caps, setCaps] = useState<Record<AutopilotPlayKey, string>>({ payment_recovery: "50", lead_followup: "25", win_back: "25", renewal_reminder: "50" });
  const [budget, setBudget] = useState("1000");
  const [quietStart, setQuietStart] = useState("10");
  const [quietEnd, setQuietEnd] = useState("20");
  const [gap, setGap] = useState("72");

  const load = useCallback(async () => {
    try {
      const d = await revenueAutopilot.overview();
      setData(d);
      setCaps({ payment_recovery: String(d.settings.daily_caps.payment_recovery), lead_followup: String(d.settings.daily_caps.lead_followup),
                win_back: String(d.settings.daily_caps.win_back), renewal_reminder: String(d.settings.daily_caps.renewal_reminder) });
      setBudget(fromMinor(d.settings.monthly_budget_paise));
      setQuietStart(String(d.settings.quiet_hours.start));
      setQuietEnd(String(d.settings.quiet_hours.end));
      setGap(String(d.settings.contact_gap_hours));
      setErr(null);
    } catch (e) {
      setErr(errorMessage(e, "Could not load revenue autopilot."));
    }
  }, []);

  useEffect(() => {
    if (manager) void load();
  }, [manager, load]);

  async function run(label: string, fn: () => Promise<unknown>, done?: string) {
    setBusy(label);
    try {
      await fn();
      if (done) toast(done, "success");
      await load();
    } catch (e) {
      toast(errorMessage(e, "That did not work."), "error");
    } finally {
      setBusy(null);
    }
  }

  async function showPreview(key: AutopilotPlayKey) {
    try {
      const p = await revenueAutopilot.preview(key);
      setPreviews((prev) => ({ ...prev, [key]: p }));
    } catch (e) {
      toast(errorMessage(e, "Could not load the preview."), "error");
    }
  }

  async function saveSettings() {
    const patch = {
      daily_caps: {
        payment_recovery: Number(caps.payment_recovery), lead_followup: Number(caps.lead_followup),
        win_back: Number(caps.win_back), renewal_reminder: Number(caps.renewal_reminder),
      },
      monthly_budget_paise: toMinor(budget) ?? -1,
      quiet_hours: { start: Number(quietStart), end: Number(quietEnd) },
      contact_gap_hours: Number(gap),
    };
    await run("settings", () => revenueAutopilot.saveSettings(patch), "Settings saved. Plays that depend on them need approval again.");
  }

  if (!manager) {
    return (
      <Page>
        <PageHeader icon={<Zap size={20} />} title="Revenue autopilot" subtitle="Only workspace owners and admins can see this page." />
      </Page>
    );
  }

  return (
    <Page>
      <PageHeader icon={<Zap size={20} />} title="Revenue autopilot"
        subtitle="Money your business is leaving on the table, the plays that recover it, and the rules you approve once. Every message follows WhatsApp's rules." />
      {err && <Alert tone="red">{err}</Alert>}
      {!data ? (err ? null : <Spinner />) : (
        <div className="space-y-5">
          {data.paused_reason === "quality_red" && (
            <Alert tone="red">All autopilot was paused automatically because your WhatsApp number quality is RED. Turn it back on once quality recovers.</Alert>
          )}

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label="On the table" value={fmtMoney(data.on_the_table.total_paise, "INR", { compact: true })} sub="Estimated this week, from your current audiences" tone={data.on_the_table.total_paise ? "green" : undefined} />
            <Stat label="Recovered this month" value={fmtMoney(data.recovered_month_paise, "INR", { compact: true })} sub="Paid within the attribution windows" tone={data.recovered_month_paise ? "green" : undefined} />
            <Stat label="Budget used this month" value={fmtMoney(data.budget.spent_paise, "INR", { compact: true })} sub={`of ${fmtMoney(data.budget.monthly_paise, "INR", { compact: true })} (estimate)`} />
            <Stat label="Number quality" value={data.quality === "UNKNOWN" ? "Unknown" : data.quality} sub={data.quality === "YELLOW" ? "Daily caps are halved" : data.quality === "RED" ? "Autopilot paused" : " "} tone={data.quality === "RED" ? "red" : undefined} />
          </div>

          <Card className="flex flex-wrap items-center justify-between gap-4 p-5">
            <div>
              <h3 className="text-[14.5px] font-semibold text-white">Pause all autopilot</h3>
              <p className="mt-1 text-[12.5px] text-white/50">One switch stops every play. Nothing is sent while it is on.</p>
            </div>
            <Toggle checked={data.paused_all} disabled={busy !== null}
              label={data.paused_all ? "Paused" : "Running"}
              onChange={(v) => void run("pause-all", () => revenueAutopilot.pauseAll(v), v ? "All autopilot paused." : "Autopilot is running again.")} />
          </Card>

          <div className="grid gap-5 xl:grid-cols-2">
            {data.plays.map((play) => (
              <PlayCard key={play.key} play={play} busy={busy} data={data}
                preview={previews[play.key]}
                onPreview={() => showPreview(play.key)}
                onToggle={(v) => run(`toggle-${play.key}`, () => revenueAutopilot.updatePlay(play.key, { enabled: v }))}
                onTemplate={(id) => run(`tpl-${play.key}`, () => revenueAutopilot.updatePlay(play.key, { template_id: id }), "Template saved.")}
                onApprove={() => run(`approve-${play.key}`, () => revenueAutopilot.approve(play.key), "Play approved. Review the first messages below.")}
                onPause={() => run(`pause-${play.key}`, () => revenueAutopilot.pause(play.key), "Play paused.")}
                onRevoke={async () => {
                  const ok = await confirm({ title: `Revoke ${play.title}?`, body: "It stops until you approve it again, and the first-batch review starts over.", confirmLabel: "Revoke", danger: true });
                  if (ok) await run(`revoke-${play.key}`, () => revenueAutopilot.revoke(play.key), "Approval revoked.");
                }}
                onDraft={() => run(`draft-${play.key}`, async () => {
                  const r = await revenueAutopilot.draftTemplate(play.key);
                  if (!r.ok) throw new Error(r.message ?? "The draft could not be made.");
                }, "Draft saved in Templates. Nothing is submitted until you submit it there.")}
                onReview={(id, approve) => run(`review-${id}`, () => (approve ? revenueAutopilot.approveReview(id) : revenueAutopilot.rejectReview(id)),
                  approve ? "First batch approved. The play runs within its rules from the next check." : "Rejected. The play is paused.")}
              />
            ))}
          </div>

          <Card className="p-5">
            <h3 className="mb-4 text-[14.5px] font-semibold text-white">Caps, budget and quiet hours</h3>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {(["payment_recovery", "lead_followup", "win_back", "renewal_reminder"] as AutopilotPlayKey[]).map((k) => (
                <Field key={k} label={`${PLAY_TITLE[k]}: messages per day`}>
                  <Input type="number" min={0} max={1000} value={caps[k]} onChange={(e) => setCaps({ ...caps, [k]: e.target.value })} />
                </Field>
              ))}
              <Field label="Monthly budget across all plays (₹, estimate)">
                <Input type="number" min={0} value={budget} onChange={(e) => setBudget(e.target.value)} />
              </Field>
              <Field label="Quiet hours: send from (hour)">
                <Input type="number" min={0} max={23} value={quietStart} onChange={(e) => setQuietStart(e.target.value)} />
              </Field>
              <Field label="Quiet hours: stop before (hour)">
                <Input type="number" min={1} max={24} value={quietEnd} onChange={(e) => setQuietEnd(e.target.value)} />
              </Field>
              <Field label="Hours between autopilot messages to one customer">
                <Input type="number" min={1} max={720} value={gap} onChange={(e) => setGap(e.target.value)} />
              </Field>
            </div>
            <p className="mt-3 text-[11.5px] text-white/40">Quiet hours use your business timezone. The budget is an estimate of Meta&apos;s per-message charges. Changing any of these asks you to approve the plays again.</p>
            <div className="mt-4"><Button size="sm" variant="soft" loading={busy === "settings"} onClick={saveSettings}>Save settings</Button></div>
          </Card>

          <Card className="p-5">
            <h3 className="mb-4 text-[14.5px] font-semibold text-white">Activity</h3>
            {data.activity.length === 0 ? (
              <p className="text-[13px] text-white/40">Nothing yet. Sends, skips and their reasons appear here.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-[12.5px] text-white/75">
                  <thead className="text-[11px] uppercase tracking-wide text-white/40">
                    <tr><th className="py-2 pr-3">When</th><th className="pr-3">Play</th><th className="pr-3">Customer</th><th className="pr-3">Result</th><th className="pr-3">₹</th></tr>
                  </thead>
                  <tbody>
                    {data.activity.map((a, i) => (
                      <tr key={i} className="border-t border-white/5">
                        <td className="py-2 pr-3 whitespace-nowrap">{when(a.at)}</td>
                        <td className="pr-3">{PLAY_TITLE[a.play] ?? a.play}</td>
                        <td className="pr-3">{a.contact}</td>
                        <td className="pr-3">{a.outcome === "skipped" ? `Skipped: ${REASON[a.reason ?? ""] ?? a.reason ?? "rule"}` : (OUTCOME[a.outcome] ?? a.outcome)}{a.in_window ? " (AI, in window)" : ""}</td>
                        <td className="pr-3">{a.amount_paise ? fmtMoney(a.amount_paise) : "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </div>
      )}
    </Page>
  );
}

const PLAY_TITLE: Record<string, string> = {
  payment_recovery: "Payment recovery",
  lead_followup: "Lead follow-up",
  win_back: "Win-back",
  renewal_reminder: "Renewal reminder",
};

function PlayCard(props: {
  play: RevenuePlay;
  data: RevenueOverview;
  busy: string | null;
  preview?: RevenuePreview;
  onPreview: () => void;
  onToggle: (v: boolean) => void;
  onTemplate: (id: string) => void;
  onApprove: () => void;
  onPause: () => void;
  onRevoke: () => void;
  onDraft: () => void;
  onReview: (id: string, approve: boolean) => void;
}) {
  const { play, data, busy } = props;
  const pending = busy !== null && busy.endsWith(play.key);
  const templates = data.templates.filter((t) => t.category === play.category);
  const canApprove = play.status !== "active" || play.blocked_reason !== null;
  const skipped = Object.entries(play.audience?.skipped ?? {});
  const est = play.audience?.estimate_paise;
  return (
    <Card className="flex flex-col gap-4 p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-[15px] font-semibold text-white">{play.title}</h3>
          <p className="mt-1 text-[12.5px] text-white/50">{PLAY_HINT[play.key]}</p>
        </div>
        <div className="flex flex-col items-end gap-2">
          <Badge tone={toneFor(play.status_label)}>{play.status_label}</Badge>
          <Toggle checked={play.enabled} disabled={busy !== null} label={play.enabled ? "On" : "Off"} onChange={props.onToggle} />
        </div>
      </div>

      <div className="grid gap-2 text-[12.5px] text-white/65 sm:grid-cols-2">
        <p><b className="text-white">{play.audience?.eligible ?? 0}</b> customers eligible now</p>
        <p>{est ? <>About <b className="text-white">{fmtMoney(est, "INR", { compact: true })}</b> <span className="text-white/40">({play.audience?.label})</span></> : <span className="text-white/40">No ₹ estimate for this audience</span>}</p>
        <p>Frequency: {play.frequency}</p>
        <p>Daily cap {play.daily_cap}{play.effective_daily_cap !== play.daily_cap ? ` (today ${play.effective_daily_cap})` : ""} · {play.category === "UTILITY" ? "Utility" : "Marketing"} template</p>
      </div>
      {skipped.length > 0 && (
        <p className="text-[12px] text-white/45">Not reached: {skipped.map(([r, n]) => `${n} ${REASON[r] ?? r}`).join(", ")}</p>
      )}

      <Field label="Template" hint={`Only approved ${play.category === "UTILITY" ? "utility" : "marketing"} templates appear here.`}>
        <Select value={play.template?.id ?? ""} disabled={busy !== null} onChange={(e) => e.target.value && props.onTemplate(e.target.value)}>
          <option value="">{templates.length ? "Choose a template" : "No approved template yet"}</option>
          {templates.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
        </Select>
      </Field>
      {!play.template && (
        <div className="flex flex-wrap items-center gap-3 text-[12.5px] text-white/50">
          <span>Need one? The template autopilot can draft it.</span>
          <Button size="sm" variant="soft" loading={busy === `draft-${play.key}`} disabled={busy !== null && !pending} onClick={props.onDraft}>Draft a template</Button>
        </div>
      )}

      {play.review && play.review_approval_id && (
        <div className="rounded-lg border border-amber-500/25 bg-amber-500/5 p-3">
          <p className="text-[13px] font-semibold text-amber-200">First-batch review</p>
          <p className="mt-1 text-[12px] text-white/55">Nothing is sent until you approve. These are the first messages, with first names only.</p>
          <ul className="mt-2 space-y-2 text-[12.5px] text-white/75">
            {play.review.map((m, i) => <li key={i} className="rounded bg-white/5 p-2"><b className="text-white">{m.first_name}</b>: {m.text}</li>)}
          </ul>
          <div className="mt-3 flex gap-2">
            <Button size="sm" loading={busy === `review-${play.review_approval_id}`} disabled={busy !== null && !pending} onClick={() => props.onReview(play.review_approval_id!, true)}>Approve first batch</Button>
            <Button size="sm" variant="ghost" disabled={busy !== null && !pending} onClick={() => props.onReview(play.review_approval_id!, false)}>Reject</Button>
          </div>
        </div>
      )}

      {props.preview && props.preview.first.length > 0 && (
        <div className="rounded-lg bg-white/5 p-3">
          <p className="text-[12px] text-white/45">First messages it would send</p>
          <ul className="mt-2 space-y-1 text-[12.5px] text-white/70">
            {props.preview.first.map((m, i) => <li key={i}><b className="text-white">{m.first_name}</b>: {m.text}</li>)}
          </ul>
        </div>
      )}
      {play.template && (
        <p className="rounded-lg bg-white/5 p-3 text-[12.5px] text-white/60"><span className="text-white/40">Message: </span>{play.template.body}</p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="soft" onClick={props.onPreview} disabled={busy !== null}>Show first messages</Button>
        {canApprove && <Button size="sm" loading={busy === `approve-${play.key}`} disabled={busy !== null && !pending} onClick={props.onApprove}>Approve play</Button>}
        {play.status === "active" && <Button size="sm" variant="ghost" disabled={busy !== null} onClick={props.onPause}>Pause</Button>}
        {play.status !== "none" && play.status !== "revoked" && <Button size="sm" variant="ghost" disabled={busy !== null} onClick={props.onRevoke}>Revoke</Button>}
      </div>

      <details className="text-[12px] text-white/45">
        <summary className="cursor-pointer">Results this month</summary>
        <p className="mt-2">{play.results.sends} sent · {play.results.replies} replied · {play.results.paid} paid · {fmtMoney(play.results.recovered_paise, "INR", { compact: true })} recovered · {play.results.failed} failed</p>
      </details>
    </Card>
  );
}
