"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { LineChart } from "lucide-react";
import { Alert, Badge, Button, Card, Field, Input, Page, PageHeader, Select, Spinner, Stat, useUi } from "@/components/ui/kit";
import { Funnel } from "@/components/ui/charts";
import { errorMessage, roi, type RoiReport } from "@/lib/api";
import { fmtMoney } from "@/lib/money";
import { useWorkspace } from "@/components/dashboard/WorkspaceContext";

/** Local calendar date as YYYY-MM-DD (not UTC, so "today" is the business's today). */
function ymd(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
function rangeFor(days: number): { from: string; to: string } {
  const to = new Date();
  const from = new Date();
  from.setDate(to.getDate() - (days - 1));
  return { from: ymd(from), to: ymd(to) };
}

const NEW_CONTACTS_HINT = "People who first messaged you, or were added by hand, in this range. Each one is counted once, when the contact is created. Hot leads are counted separately.";

export default function RoiPage() {
  const { toast } = useUi();
  const { role } = useWorkspace();
  const canEditSettings = role === "owner" || role === "admin";
  const [days, setDays] = useState(30);
  const [range, setRange] = useState(() => rangeFor(30));
  const [r, setR] = useState<RoiReport | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [minutes, setMinutes] = useState("2");
  const [savingMinutes, setSavingMinutes] = useState(false);

  useEffect(() => {
    let live = true;
    setR(null);
    roi.report(range).then((x) => live && setR(x)).catch((e) => live && setErr(errorMessage(e, "Couldn't load the ROI report.")));
    return () => { live = false; };
  }, [range]);

  useEffect(() => {
    roi.settings().then((x) => setMinutes(String(x.minutes_per_reply))).catch(() => undefined);
  }, []);

  const pick = (n: number) => { setDays(n); setRange(rangeFor(n)); };

  const saveMinutes = async () => {
    const value = Number(minutes);
    if (!Number.isFinite(value) || value < 0.5 || value > 30) { setErr("Minutes per reply must be between 0.5 and 30."); return; }
    setSavingMinutes(true);
    try {
      const x = await roi.saveSettings(value);
      setMinutes(String(x.minutes_per_reply));
      setRange((rg) => ({ ...rg }));  // re-fetch so the estimate updates
      toast("Saved");
    } catch (e) {
      setErr(errorMessage(e, "Couldn't save that."));
    } finally {
      setSavingMinutes(false);
    }
  };

  return (
    <Page>
      <PageHeader icon={<LineChart size={20} />} title="ROI" subtitle="What TalkForGrow brought in: the lead-to-payment funnel, money collected, and the time your AI saved."
        actions={
          <div className="flex flex-wrap items-end gap-2">
            <Field label="Range">
              <Select value={days} onChange={(e) => pick(Number(e.target.value))} className="!w-40" aria-label="Date range">
                <option value={7}>Last 7 days</option>
                <option value={30}>Last 30 days</option>
                <option value={90}>Last 90 days</option>
              </Select>
            </Field>
          </div>
        } />

      {err && <Alert onClose={() => setErr(null)}>{err}</Alert>}
      {!r ? <Spinner /> : (
        <div className="space-y-5">
          <p className="text-[12.5px] text-white/45">{r.from} to {r.to} · {r.timezone}</p>

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label="Collected via TalkForGrow" value={fmtMoney(r.revenue.collected, "INR", { compact: true })} sub={`${r.revenue.links_paid} of ${r.revenue.links_created} payment links paid`} tone={r.revenue.collected ? "green" : undefined} />
            <Stat label="Deals won" value={fmtMoney(r.revenue.deals_won_value, "INR", { compact: true })} sub={`${r.revenue.deals_won} deal${r.revenue.deals_won === 1 ? "" : "s"} won`} />
            <Stat label="AI replies" value={r.ai_impact.ai_replies} sub={r.ai_impact.handoff_rate === null ? "No chats yet" : `${r.ai_impact.handoff_rate}% of chats handed to your team`} />
            <Stat label="Hours saved (estimate)" value={r.ai_impact.hours_saved_estimate} sub={`${r.ai_impact.ai_replies} AI replies × ${r.ai_impact.minutes_per_reply} min each`} />
          </div>

          <div className="grid gap-5 lg:grid-cols-2">
            <Card className="p-5">
              <h3 className="mb-4 text-[14.5px] font-semibold text-white">Funnel</h3>
              <Funnel steps={r.funnel.map((f) => ({ label: f.stage, value: f.count, color: "var(--brand)", title: f.stage === "New contacts" ? NEW_CONTACTS_HINT : undefined }))} />
              <p className="mt-3 text-[11.5px] text-white/40">Payments are payment links paid in the range.</p>
            </Card>

            <Card className="p-5">
              <h3 className="mb-4 text-[14.5px] font-semibold text-white">Where the money came from</h3>
              {r.revenue.by_source.length === 0 ? (
                <p className="text-[13px] text-white/40">No payments were received in this range.</p>
              ) : (
                <ul className="space-y-2">
                  {r.revenue.by_source.map((s) => (
                    <li key={s.source} className="flex items-center justify-between rounded-lg bg-white/[0.04] px-3 py-2 text-[13px]">
                      <span className="text-white/85">{s.label}</span>
                      <span className="text-white/55"><b className="text-white">{fmtMoney(s.amount, "INR", { compact: true })}</b> · {s.count} paid</span>
                    </li>
                  ))}
                </ul>
              )}
              <p className="mt-3 text-[11.5px] text-white/40">Unattributed means the payment link was created before we started recording where it came from.</p>
            </Card>
          </div>

          <Card className="p-5">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
              <h3 className="text-[14.5px] font-semibold text-white">AI impact <Badge tone="yellow" className="ml-2">Estimate</Badge></h3>
              {canEditSettings && (
                <div className="flex items-end gap-2">
                  <Field label="Minutes saved per AI reply">
                    <Input type="number" min={0.5} max={30} step={0.5} value={minutes} onChange={(e) => setMinutes(e.target.value)} className="!w-28" />
                  </Field>
                  <Button size="sm" variant="soft" loading={savingMinutes} onClick={saveMinutes}>Save</Button>
                </div>
              )}
            </div>
            <div className="grid gap-3 text-[13px] text-white/70 sm:grid-cols-3">
              <p><b className="text-white">{r.ai_impact.ai_replies}</b> replies written by the AI</p>
              <p><b className="text-white">{r.ai_impact.team_replies}</b> replies written by your team</p>
              <p><b className="text-white">{r.ai_impact.conversations_handed_to_team}</b> chats your team picked up</p>
            </div>
            <p className="mt-3 text-[11.5px] text-white/40">Hours saved is an estimate: AI replies × {r.ai_impact.minutes_per_reply} minutes per reply. Change the number above to match how long a reply takes your team.</p>
          </Card>

          {r.autopilot && (
            <Card className="p-5">
              <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                <h3 className="text-[14.5px] font-semibold text-white">Recovered by autopilot</h3>
                <Link href="/dashboard/revenue-autopilot" className="text-[12.5px] text-white/50 hover:text-white">Open revenue autopilot</Link>
              </div>
              <p className="mb-4 text-[13px] text-white/70"><b className="text-white">{fmtMoney(r.autopilot.recovered_paise, "INR", { compact: true })}</b> paid after an autopilot message, from <b className="text-white">{r.autopilot.sends}</b> sends in this range.</p>
              {r.autopilot.by_play.length === 0 ? (
                <p className="text-[13px] text-white/40">No autopilot sends in this range yet.</p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-[12.5px] text-white/75">
                    <thead className="text-[11px] uppercase tracking-wide text-white/40">
                      <tr><th className="py-2 pr-3">Play</th><th className="pr-3">Sends</th><th className="pr-3">Replies</th><th className="pr-3">Paid</th><th className="pr-3">Recovered</th></tr>
                    </thead>
                    <tbody>
                      {r.autopilot.by_play.map((p) => (
                        <tr key={p.key} className="border-t border-white/5">
                          <td className="py-2 pr-3">{p.title}</td>
                          <td className="pr-3">{p.sends}</td>
                          <td className="pr-3">{p.replies}</td>
                          <td className="pr-3">{p.paid}</td>
                          <td className="pr-3">{fmtMoney(p.recovered_paise, "INR", { compact: true })}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              <p className="mt-3 text-[11.5px] text-white/40">Counted when a customer pays within 7 days of a payment reminder, or within 14 days of a win-back, follow-up or renewal message. Not billed.</p>
            </Card>
          )}

          <Card className="p-5">
            <h3 className="mb-4 text-[14.5px] font-semibold text-white">Campaigns in this range</h3>
            {r.broadcast_results.length === 0 ? (
              <p className="text-[13px] text-white/40">No campaigns were started in this range.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-[13px]">
                  <thead className="text-white/45">
                    <tr><th className="pb-2 font-medium">Campaign</th><th className="pb-2 text-right font-medium">Sent</th><th className="pb-2 text-right font-medium">Delivered</th><th className="pb-2 text-right font-medium">Read</th><th className="pb-2 text-right font-medium">Replied</th><th className="pb-2 text-right font-medium">Paid (₹)</th></tr>
                  </thead>
                  <tbody className="text-white/80">
                    {r.broadcast_results.map((b) => (
                      <tr key={b.id} className="border-t border-white/5">
                        <td className="py-2 pr-3 text-white">{b.name}</td>
                        <td className="py-2 text-right">{b.sent}</td>
                        <td className="py-2 text-right">{b.delivered}</td>
                        <td className="py-2 text-right">{b.read}</td>
                        <td className="py-2 text-right">{b.replied}</td>
                        <td className="py-2 text-right">{b.links_paid ? fmtMoney(b.paid_amount, "INR", { compact: true }) : "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <p className="mt-3 text-[11.5px] text-white/40">Delivery figures are each campaign&apos;s own totals. Paid is payment links sent from that campaign.</p>
              </div>
            )}
          </Card>
        </div>
      )}
    </Page>
  );
}
