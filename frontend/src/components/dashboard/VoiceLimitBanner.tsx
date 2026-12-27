"use client";

import { useEffect, useState } from "react";
import { Alert } from "@/components/ui/kit";
import { voice, type VoiceStatus } from "@/lib/api";

/** Shown on every dashboard page (inbox and home included) while the workspace is over its voice minutes for the month. It only
 *  tells the owner what customers now see; nothing here changes usage or sends a message. */
export default function VoiceLimitBanner() {
  const [status, setStatus] = useState<VoiceStatus | null>(null);

  useEffect(() => {
    let alive = true;
    voice.status().then((s) => { if (alive) setStatus(s); }).catch(() => {});
    return () => { alive = false; };
  }, []);

  if (!status?.over_limit) return null;
  return (
    <div className="px-4 pt-3 sm:px-6">
      <Alert tone="yellow">Voice note limit reached for this month — customers are asked to type.</Alert>
    </div>
  );
}
