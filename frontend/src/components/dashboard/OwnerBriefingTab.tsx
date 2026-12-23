"use client";

import { useEffect, useState } from "react";
import { BellRing, CheckCircle2, MessageSquare } from "lucide-react";
import { Alert, Button, Card, Field, Input, Select, Spinner, Toggle, fmtDateTime, useUi } from "@/components/ui/kit";
import { briefing, errorMessage, type BriefingSettings } from "@/lib/api";
import { UpgradeGate, useHasFeature } from "./UpgradeGate";

/** Sends happen between 06:00 and 23:00 only (O9). The backend accepts any hour; the picker does not offer the night hours. */
const HOURS = Array.from({ length: 18 }, (_, i) => i + 6);
const hourLabel = (h: number) => `${String(h).padStart(2, "0")}:00`;

/** Owner's daily WhatsApp briefing (Pro/Premium). The briefing is sent from TalkForGrow's own number, never the workspace's. */
export default function OwnerBriefingTab() {
  const { toast } = useUi();
  const hasFeature = useHasFeature("owner_briefing");
  const [s, setS] = useState<BriefingSettings | null>(null);
  const [enabled, setEnabled] = useState(false);
  const [sendHour, setSendHour] = useState(8);
  const [ownerName, setOwnerName] = useState("");
  const [ownerPhone, setOwnerPhone] = useState("");
  const [optIn, setOptIn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const applyServer = (x: BriefingSettings) => {
    setS(x);
    setEnabled(x.enabled);
    setSendHour(x.send_hour);
    setOwnerName(x.owner_name ?? "");
    setOwnerPhone(x.owner_phone ? `+${x.owner_phone}` : "");
    setOptIn(x.opted_in);
  };

  useEffect(() => {
    if (!hasFeature) return;
    let live = true;
    briefing.settings().then((x) => live && applyServer(x)).catch((e) => live && setErr(errorMessage(e, "Couldn't load the briefing settings.")));
    return () => { live = false; };
  }, [hasFeature]);

  if (!hasFeature) return <UpgradeGate feature="owner_briefing" inline />;
  if (!s) return err ? <Alert onClose={() => setErr(null)}>{err}</Alert> : <Spinner />;

  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      applyServer(await briefing.save({ enabled, send_hour: sendHour, owner_phone: ownerPhone.trim() || null, owner_name: ownerName.trim() || null, owner_opt_in: optIn }));
      toast("Briefing settings saved");
    } catch (e) {
      setErr(errorMessage(e, "Couldn't save the briefing settings."));
    } finally {
      setBusy(false);
    }
  };

  const last = s.last;
  return (
    <div className="space-y-5">
      {err && <Alert onClose={() => setErr(null)}>{err}</Alert>}
      {!s.platform_ready && s.platform_problem && <Alert tone="yellow">{s.platform_problem} Briefings won&apos;t go out until it is.</Alert>}

      <Card className="p-5">
        <div className="mb-3 flex items-center gap-2"><BellRing size={17} className="text-white/60" /><h3 className="text-[15px] font-semibold text-white">Daily business summary on WhatsApp</h3></div>
        <p className="mb-5 max-w-2xl text-[13px] text-white/55">Every morning, the owner gets yesterday&apos;s numbers: chats, new and hot leads, AI and team replies, campaign results, payments, and who is waiting for a reply.</p>

        <div className="space-y-4">
          <div className="flex items-center justify-between gap-4 rounded-xl bg-white/[0.04] px-4 py-3">
            <div><p className="text-[13.5px] font-medium text-white">Send the daily briefing</p><p className="text-[12px] text-white/45">Off by default. Needs the owner&apos;s opt-in below.</p></div>
            <Toggle checked={enabled} onChange={setEnabled} label="Send the daily briefing" />
          </div>

          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="Owner's name" hint="Used to greet them in the message.">
              <Input value={ownerName} onChange={(e) => setOwnerName(e.target.value)} placeholder="Asha" maxLength={60} />
            </Field>
            <Field label="Owner's WhatsApp number" hint="Their personal number, with the country code.">
              <Input value={ownerPhone} onChange={(e) => setOwnerPhone(e.target.value)} placeholder="+91 98765 43210" />
            </Field>
            <Field label="Send time" hint={`In ${s.timezone}`}>
              <Select value={sendHour} onChange={(e) => setSendHour(Number(e.target.value))}>
                {HOURS.map((h) => <option key={h} value={h}>{hourLabel(h)}</option>)}
                {!HOURS.includes(sendHour) && <option value={sendHour} disabled>{hourLabel(sendHour)} (outside 06:00–23:00)</option>}
              </Select>
            </Field>
          </div>

          <label className="flex items-start gap-3 rounded-xl border border-white/10 px-4 py-3 text-[13px] text-white/75">
            <input type="checkbox" checked={optIn} onChange={(e) => setOptIn(e.target.checked)} className="mt-0.5 h-4 w-4 accent-[var(--brand)]" />
            <span>The owner has agreed to receive this daily summary on WhatsApp from TalkForGrow. They can reply <b className="text-white">STOP</b> at any time to turn it off.</span>
          </label>

          <div className="flex flex-wrap items-center gap-3">
            <Button onClick={save} loading={busy}>Save</Button>
            {s.opted_in && <span className="inline-flex items-center gap-1.5 text-[12.5px] text-white/55"><CheckCircle2 size={14} className="text-brand" /> Opted in {fmtDateTime(s.opted_in_at)}</span>}
            {s.opted_out_at && !s.opted_in && <span className="text-[12.5px] text-amber-200/80">Stopped by the owner {fmtDateTime(s.opted_out_at)}. Tick the box again to restart.</span>}
          </div>
        </div>
      </Card>

      <Card className="p-5">
        <h3 className="mb-3 text-[15px] font-semibold text-white">Last briefing</h3>
        {!last.date ? (
          <p className="text-[13px] text-white/45">Nothing has been sent yet.</p>
        ) : last.status === "sent" ? (
          <p className="text-[13.5px] text-emerald-200">Sent {fmtDateTime(last.sent_at)}.</p>
        ) : last.status === "failed" ? (
          <Alert>Daily briefing could not be sent: {last.reason ?? "unknown reason"} <span className="block text-[12px] opacity-70">Attempted {last.attempts} time{last.attempts === 1 ? "" : "s"} on {last.date}.</span></Alert>
        ) : (
          <p className="text-[13px] text-white/55">Attempt in progress for {last.date}.</p>
        )}
      </Card>

      <Card className="p-5">
        <div className="mb-3 flex items-center gap-2"><MessageSquare size={16} className="text-white/60" /><h3 className="text-[15px] font-semibold text-white">What the owner receives</h3></div>
        <p className="rounded-xl bg-white/[0.04] px-4 py-3 text-[13px] leading-relaxed text-white/75">
          Good morning Asha, here is your TalkForGrow summary for 17 Dec 2026.<br /><br />
          Chats and leads: 24 chats, 9 new leads, 3 hot<br />
          Replies: AI 41, team 12<br />
          Campaigns: 180 sent, 171 delivered, 96 read<br />
          Payments: 6 links sent, 4 paid, ₹18,500 collected<br />
          Waiting for your reply: Karan, Priya, Meena<br /><br />
          Open your dashboard for the full report.<br />
          <span className="text-white/45">[Open dashboard]</span>
        </p>
        <p className="mt-2 text-[12px] text-white/40">Example only. Sent as a Meta-approved utility template from TalkForGrow&apos;s WhatsApp number.</p>
      </Card>
    </div>
  );
}
