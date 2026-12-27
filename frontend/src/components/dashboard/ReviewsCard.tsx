"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Alert, Badge, Button, Card, Field, Input, Select, Spinner, Stat, useUi } from "@/components/ui/kit";
import { errorMessage, reviewEngine, templates, type ReviewOverview, type Template } from "@/lib/api";
import { useHasFeature } from "@/components/dashboard/UpgradeGate";

const TEMPLATE_TONE: Record<string, "green" | "yellow" | "red" | "gray"> = { draft: "gray", pending: "yellow", approved: "green", rejected: "red", paused: "yellow", disabled: "gray" };

/** Reviews card (Phase 3B). Shown on the AI actions page for plans with the review engine. Nothing here decides who gets the link:
 *  the review request goes to every eligible customer (Google policy). The private option is a separate line of the message. */
export function ReviewsCard() {
  const on = useHasFeature("review_engine");
  if (!on) return null;
  return <ReviewsCardBody />;
}

function ReviewsCardBody() {
  const { toast, confirm } = useUi();
  const [data, setData] = useState<ReviewOverview | null>(null);
  const [approved, setApproved] = useState<Template[]>([]);
  const [link, setLink] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [overview, tpls] = await Promise.all([reviewEngine.overview(), templates.list({ status: "approved", category: "MARKETING" })]);
      setData(overview);
      setApproved(tpls);
      setLink((current) => current || overview.review_link || "");
      setErr(null);
    } catch (e) {
      setErr(errorMessage(e, "Could not load the review requests."));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function run(key: string, fn: () => Promise<unknown>, ok: string) {
    setBusy(key);
    try {
      await fn();
      toast(ok, "success");
      await load();
    } catch (e) {
      toast(errorMessage(e, "That did not work."), "error");
    } finally {
      setBusy(null);
    }
  }

  if (err) return <Card className="p-5"><Alert tone="red">{err}</Alert></Card>;
  if (!data) return <Card className="p-5"><Spinner /></Card>;

  const needsApproval = data.first_batch_status === "pending" || data.status === "Not approved";
  const active = data.status === "Active";

  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-[15px] font-semibold text-white">Reviews</h2>
          <p className="mt-1 text-[13px] text-white/55">{data.description}</p>
        </div>
        <Badge tone={active ? "green" : data.status === "Paused" ? "yellow" : "gray"}>{data.status}</Badge>
      </div>

      {data.problem_text && <div className="mt-3"><Alert tone="yellow">{data.problem_text}</Alert></div>}

      <div className="mt-4">
        {data.template ? (
          <div className="flex flex-wrap items-center gap-2 text-[13px]">
            <span className="text-white/60">Review template:</span>
            <span className="text-white">{data.template.name}</span>
            <Badge tone={TEMPLATE_TONE[data.template.status] ?? "gray"}>{data.template.status}</Badge>
            {data.template.status === "draft" && (
              <Link className="underline" href="/dashboard/templates">Submit it in Templates for Meta&apos;s approval</Link>
            )}
            {data.template.status === "rejected" && data.template.rejection_reason && (
              <span className="text-white/60">Meta said: {data.template.rejection_reason}</span>
            )}
            {data.template.status === "pending" && <span className="text-white/60">Waiting for Meta. The play starts once it is approved.</span>}
          </div>
        ) : (
          <Button size="sm" variant="soft" loading={busy === "draft"} onClick={() => run("draft", () => reviewEngine.createTemplateDraft(), "Review template drafted. Submit it from Templates.")}>
            Create review template draft
          </Button>
        )}
      </div>

      <div className="mt-4 grid gap-4 md:grid-cols-2">
        <Field label="Your Google review link" hint="Must start with https:// and point to Google (for example a g.page link).">
          <div className="flex gap-2">
            <Input value={link} onChange={(e) => setLink(e.target.value)} placeholder="https://g.page/r/your-business/review" />
            <Button size="sm" variant="soft" loading={busy === "link"} disabled={!link.trim()} onClick={() => run("link", () => reviewEngine.saveLink(link.trim()), "Review link saved.")}>
              Save
            </Button>
          </div>
        </Field>
        <Field label="Message template" hint="Only approved marketing templates. It must include 'Tell us privately' so customers can send private feedback.">
          <Select value={data.template_id ?? ""} disabled={busy !== null} onChange={(e) => e.target.value && run("tpl", () => reviewEngine.chooseTemplate(e.target.value), "Template saved.")}>
            <option value="">{approved.length ? "Choose a template" : "No approved marketing template yet"}</option>
            {approved.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </Select>
        </Field>
      </div>

      <p className="mt-4 text-[12.5px] text-white/55">{data.frequency}. Quiet hours and the 72-hour gap between messages still apply.</p>

      <div className="mt-4 flex flex-wrap gap-2">
        {needsApproval && (
          <Button size="sm" loading={busy === "approve"} onClick={() => run("approve", () => reviewEngine.approve(), "Review requests approved for the first batch.")}>
            Approve review requests
          </Button>
        )}
        {data.pending_review_id && (
          <>
            <Button size="sm" variant="soft" loading={busy === "rv-ok"} onClick={() => run("rv-ok", () => reviewEngine.approveReview(data.pending_review_id as string), "First batch approved.")}>
              Approve first batch
            </Button>
            <Button size="sm" variant="ghost" loading={busy === "rv-no"} onClick={async () => {
              const ok = await confirm({ title: "Reject this first batch?", body: "Rejecting it pauses review requests until you approve again.", confirmLabel: "Reject", danger: true });
              if (ok) void run("rv-no", () => reviewEngine.rejectReview(data.pending_review_id as string), "First batch rejected. Review requests are paused.");
            }}>
              Reject
            </Button>
          </>
        )}
        {active && (
          <Button size="sm" variant="ghost" loading={busy === "pause"} onClick={() => run("pause", () => reviewEngine.pause(), "Review requests paused.")}>Pause</Button>
        )}
      </div>

      <div className="mt-5 grid gap-3 sm:grid-cols-2">
        <Stat label="Review requests sent (30 days)" value={String(data.stats.requests_sent_30d)} />
        <Stat label="Private feedback (90 days)" value={String(data.stats.private_feedback_90d)} sub="Customers who chose 'Tell us privately'. A person replies to them." />
      </div>
      <p className="mt-3 text-[12px] text-white/45">{data.stats.link_clicks_note}</p>
    </Card>
  );
}
