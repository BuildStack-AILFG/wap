import type { OnboardingItem } from "@/lib/api";

/** Shown while a first campaign's audience has nobody who can receive a message yet (Phase 2E). It stays waiting; it never sends. */
export const CONTACTS_WAIT_TEXT = "Waiting for contacts — add contacts to this segment or change the audience";

export function waitingForContacts(item: OnboardingItem): boolean {
  return item.type === "first_campaign" && item.status === "waiting" && item.applied_ref?.waiting_kind === "contacts";
}

/** The link to fix it: the segment list when the campaign has a segment, otherwise the contacts list. */
export function contactsWaitLink(item: OnboardingItem): { href: string; label: string } {
  return item.applied_ref?.segment_id
    ? { href: "/dashboard/segments", label: "Open segments" }
    : { href: "/dashboard/contacts", label: "Open contacts" };
}
