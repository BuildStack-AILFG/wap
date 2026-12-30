"use client";

import { useCallback, useEffect, useState } from "react";
import { Sparkles } from "lucide-react";
import { Alert, Badge, Button, Card, Field, Input, Page, PageHeader, Spinner, Stat, useUi } from "@/components/ui/kit";
import { aiCoach, errorMessage, type CoachReport, type CoachSuggestion, type GuardCounts } from "@/lib/api";

const TEXT_AREA = "w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-[13.5px] text-white placeholder:text-white/35 focus:outline-none focus:ring-1 focus:ring-white/30";

function minutes(m: number | null): string {
  if (m === null) return "No replies yet";
  if (m < 60) return `${Math.round(m)} min`;
  return `${(m / 60).toFixed(1)} h`;
}

function weekLabel(iso: string): string {
  return `Week of ${new Date(`${iso}T00:00:00`).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" })}`;
}

// Phase 3C: what the guards did for customers in the last 7 days. Live counts, so it shows even before a weekly report exists.
function GuardCard() {
  const [counts, setCounts] = useState<GuardCounts | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    aiCoach.guards().then(setCounts).catch(() => setFailed(true));
  }, []);
  return (
    <Card className="p-5">
      <h2 className="text-[15px] font-semibold text-white">Guard replies, last 7 days</h2>
      <p className="mt-1 text-[13px] text-white/55">Times the guards answered instead of the AI, or stopped a send to keep the business in scope and safe.</p>
      {failed && <Alert tone="red">Could not load the guard counts.</Alert>}
      {!failed && !counts && <Spinner />}
      {counts && (
        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Stat label="Out-of-scope refusals" value={String(counts.out_of_scope)} sub="Off-business questions politely declined" />
          <Stat label="Health handoffs" value={String(counts.health_handoffs)} sub={`${counts.health_emergencies} emergencies sent to 112 and staff`} />
          <Stat label="Blocked commerce" value={String(counts.blocked_commerce)} sub="Medicine orders or catalogs held back" />
          <Stat label="Blocked AI replies" value={String(counts.blocked_output)} sub="Off-business output replaced with a refusal" />
        </div>
      )}
    </Card>
  );
}

export default function AiCoachPage() {
  const { toast } = useUi();
  const [report, setReport] = useState<CoachReport | null | undefined>(undefined);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, { title: string; content: string }>>({});

  const load = useCallback(async () => {
    try {
      const r = await aiCoach.latest();
      setReport(r.report);
      setDrafts(Object.fromEntries((r.report?.suggestions ?? []).map((s) => [s.id, { title: s.title ?? "", content: s.content ?? "" }])));
      setErr(null);
    } catch (e) {
      setErr(errorMessage(e, "Could not load the AI coach."));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function buildNow() {
    setBusy("run");
    try {
      await aiCoach.run();
      toast("This week's report is ready.", "success");
      await load();
    } catch (e) {
      toast(errorMessage(e, "Could not build the report."), "error");
    } finally {
      setBusy(null);
    }
  }

  async function decide(s: CoachSuggestion, action: "accept" | "dismiss") {
    setBusy(`${action}-${s.id}`);
    try {
      const d = drafts[s.id];
      if (action === "accept" && d && (d.title !== (s.title ?? "") || d.content !== (s.content ?? ""))) {
        await aiCoach.edit(s.id, { title: d.title.trim() || undefined, content: d.content.trim() || undefined });
      }
      if (action === "accept") {
        await aiCoach.accept(s.id);
        toast("Added to your AI's knowledge base.", "success");
      } else {
        await aiCoach.dismiss(s.id);
        toast("Dismissed. Nothing was added.", "success");
      }
      await load();
    } catch (e) {
      toast(errorMessage(e, "That did not work."), "error");
    } finally {
      setBusy(null);
    }
  }

  return (
    <Page>
      <PageHeader icon={<Sparkles size={20} />} title="AI coach" subtitle="What customers asked that your AI could not answer this week, with draft answers you can accept, edit or dismiss." />
      {err && <Alert tone="red">{err}</Alert>}
      {report === undefined && !err && <Spinner />}

      <GuardCard />

      {report === null && (
        <Card className="p-6">
          <p className="text-[14px] text-white/70">No report yet. One is made each Monday morning. You can also build this week&apos;s report now.</p>
          <div className="mt-4"><Button loading={busy === "run"} onClick={buildNow}>Build this week&apos;s report</Button></div>
        </Card>
      )}

      {report && (
        <>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-[13px] text-white/55">{weekLabel(report.week_start)} · the last {report.data.window.days} days</p>
            <Button size="sm" variant="soft" loading={busy === "run"} onClick={buildNow}>Build this week&apos;s report now</Button>
          </div>

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label="Conversations" value={String(report.data.conversations)} />
            <Stat label="Questions the AI was unsure about" value={String(report.data.flagged_replies)} />
            <Stat label="Median first reply" value={minutes(report.data.slow_replies.median_first_reply_minutes)} sub={`${report.data.slow_replies.replies_measured} conversations measured`} />
            <Stat label="Unanswered for over 2 hours" value={String(report.data.slow_replies.unanswered_over_2h)} tone={report.data.slow_replies.unanswered_over_2h ? "red" : undefined} />
          </div>

          <Card className="p-5">
            <h2 className="text-[15px] font-semibold text-white">Who answers</h2>
            <p className="mt-2 text-[13.5px] text-white/70">
              {report.data.handling.ai_share === null
                ? "No business replies this week."
                : `The AI wrote ${Math.round(report.data.handling.ai_share * 100)}% of business replies. Your team wrote the rest (${report.data.handling.team_messages} messages).`}
            </p>
          </Card>

          <Card className="p-5">
            <h2 className="text-[15px] font-semibold text-white">Top unanswered themes</h2>
            {report.data.themes.length === 0 ? (
              <p className="mt-2 text-[13.5px] text-white/60">Nothing the AI could not answer this week.</p>
            ) : (
              <ul className="mt-3 space-y-3">
                {report.data.themes.map((t) => (
                  <li key={t.label} className="rounded-lg border border-white/10 p-3">
                    <div className="flex items-center justify-between gap-3">
                      <span className="text-[14px] font-medium text-white">{t.label}</span>
                      <Badge tone="gray">{t.count} {t.count === 1 ? "question" : "questions"}</Badge>
                    </div>
                    {t.examples.map((ex) => <p key={ex} className="mt-1.5 text-[12.5px] text-white/55">“{ex}”</p>)}
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card className="p-5">
            <h2 className="text-[15px] font-semibold text-white">Draft FAQ answers</h2>
            <p className="mt-1 text-[12.5px] text-white/50">Drafts only. Nothing is added to your AI&apos;s knowledge until you accept it. Check every answer first, especially the placeholders in square brackets.</p>
            {(report.suggestions ?? []).length === 0 && <p className="mt-3 text-[13.5px] text-white/60">No suggestions this week.</p>}
            <ul className="mt-4 space-y-4">
              {(report.suggestions ?? []).map((s) => {
                const d = drafts[s.id] ?? { title: s.title ?? "", content: s.content ?? "" };
                const draft = s.status === "draft";
                return (
                  <li key={s.id} className="rounded-lg border border-white/10 p-4">
                    <div className="flex items-center justify-between gap-3">
                      <span className="text-[13.5px] font-medium text-white">{s.question}</span>
                      <Badge tone={s.status === "accepted" ? "green" : s.status === "dismissed" ? "gray" : "yellow"}>
                        {s.status === "draft" ? "Draft" : s.status === "accepted" ? "Added" : "Dismissed"}
                      </Badge>
                    </div>
                    {draft ? (
                      <div className="mt-3 space-y-3">
                        <Field label="Title">
                          <Input value={d.title} onChange={(e) => setDrafts((all) => ({ ...all, [s.id]: { ...d, title: e.target.value } }))} />
                        </Field>
                        <Field label="Answer (review before accepting)">
                          <textarea className={TEXT_AREA} rows={4} value={d.content} onChange={(e) => setDrafts((all) => ({ ...all, [s.id]: { ...d, content: e.target.value } }))} />
                        </Field>
                        <div className="flex flex-wrap gap-2">
                          <Button size="sm" loading={busy === `accept-${s.id}`} onClick={() => decide(s, "accept")}>Accept and add</Button>
                          <Button size="sm" variant="ghost" loading={busy === `dismiss-${s.id}`} onClick={() => decide(s, "dismiss")}>Dismiss</Button>
                        </div>
                      </div>
                    ) : (
                      <p className="mt-2 whitespace-pre-wrap text-[12.5px] text-white/55">{s.content}</p>
                    )}
                  </li>
                );
              })}
            </ul>
          </Card>
        </>
      )}
    </Page>
  );
}
