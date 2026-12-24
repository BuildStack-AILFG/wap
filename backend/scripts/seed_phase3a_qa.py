"""Phase 3A QA seed: revenue autopilot situations for the premium QA workspace. Run after seed_qa.py.

SAFETY: only the QA database `wa_qa` on localhost:55433, like seed_qa.py. It refuses any other URL.
It adds: quiet leads (business replied, then silent 30 hours), an extra unpaid link, lapsed paid customers (no message for
150 days), renewal dates in the owner's timezone, and approved UTILITY templates for payment reminders and renewal notices.
Meta, WhatsApp and AI are never called. Run it once; it refuses to add rows twice.

Usage (from backend/, with the QA database variables set, as in seed_qa.py):
  .venv\\Scripts\\python.exe scripts\\seed_phase3a_qa.py
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

QA_URL = "postgresql://postgres:postgres@localhost:55433/wa_qa"
OWNER = "qa-premium@qa.example.com"
TAG = "phase3a_qa"


def guard() -> None:
    parts = urlsplit(os.environ.get("DATABASE_URL", ""))
    if parts.hostname != "localhost" or parts.port != 55433 or parts.path.lstrip("/") != "wa_qa":
        sys.exit("REFUSED: DATABASE_URL must be postgresql://...@localhost:55433/wa_qa (the QA database). Nothing was changed.")


def main() -> None:
    guard()
    from app.models.billing import PaymentLink
    from app.models.contact import Contact
    from app.models.conversation import Conversation
    from app.models.tenant import Tenant, TenantMembership, User
    from app.models.template import WhatsAppTemplate
    from app.models.whatsapp_account import WhatsAppAccount

    engine = create_engine(os.environ.get("DATABASE_URL_SYNC") or QA_URL.replace("postgresql://", "postgresql+psycopg://"))
    now = datetime.now(timezone.utc)
    with Session(engine) as db:
        user = db.execute(select(User).where(User.email == OWNER)).scalar_one()
        mem = db.execute(select(TenantMembership).where(TenantMembership.user_id == user.id)).scalars().first()
        tenant = db.get(Tenant, mem.tenant_id)
        if (tenant.settings or {}).get(TAG):
            sys.exit("Already seeded: this workspace has the Phase 3A QA rows. Nothing was changed.")
        tid = tenant.id
        acct = db.execute(select(WhatsAppAccount).where(WhatsAppAccount.tenant_id == tid)).scalars().first()
        tz = ZoneInfo("Asia/Kolkata")
        today = now.astimezone(tz).date()

        # Quiet leads: the business replied, then nothing for 30 hours (lead follow-up, outside the 24h window -> template).
        quiet = db.execute(select(Contact).where(Contact.tenant_id == tid, Contact.phone.like("9199000004%")).order_by(Contact.phone)).scalars().all()
        for c in quiet[:3]:
            conv = db.execute(select(Conversation).where(Conversation.contact_id == c.id)).scalars().first()
            conv.last_inbound_at = now - timedelta(hours=31)
            conv.last_message_at = now - timedelta(hours=30)
            conv.last_message_preview = "Yes! Want the floor plan?"

        # Unpaid links older than 24 hours (payment recovery). The seeded one is 30 days old; add one 2 days old.
        db.add(PaymentLink(tenant_id=tid, contact_id=quiet[2].id, razorpay_link_id="plink_qa_premium_unpaid2", reference_id="qa-premium-3",
                           short_url="https://rzp.io/qa-unpaid-2", amount=2500, currency="INR", description="Class fee", status="created",
                           source="flow", created_at=now - timedelta(days=2)))

        # Lapsed customers: paid 120 days ago, no message for 150 days (win-back).
        for i, name in enumerate(["Lapsed One", "Lapsed Two", "Lapsed Three"]):
            c = Contact(tenant_id=tid, name=f"QA {name}", phone=f"9199000049{i:02d}", tags=[], source="qa_seed", custom_fields={},
                        opted_out=False, whatsapp_opt_in=True, opt_in_source="qa_seed", opt_in_at=now - timedelta(days=200),
                        last_contacted_at=now - timedelta(days=150))
            db.add(c)
            db.flush()
            db.add(Conversation(tenant_id=tid, account_id=acct.id, contact_id=c.id, status="open", inbox_status="bot", unread_count=0,
                                last_inbound_at=now - timedelta(days=150), last_message_at=now - timedelta(days=150), last_message_preview="Thanks!"))
            db.add(PaymentLink(tenant_id=tid, contact_id=c.id, razorpay_link_id=f"plink_qa_premium_lapsed_{i}", reference_id=f"qa-premium-lapsed-{i}",
                               short_url=f"https://rzp.io/qa-lapsed-{i}", amount=2000, currency="INR", description="Session pack", status="paid",
                               paid_at=now - timedelta(days=120), source="flow"))

        # Renewal dates: one due in 2 days (inside the 3-day window), one in 12 days (outside it).
        for name, phone, days in [("Renewal Soon", "919900004950", 2), ("Renewal Later", "919900004951", 12)]:
            db.add(Contact(tenant_id=tid, name=f"QA {name}", phone=phone, tags=[], source="qa_seed",
                           custom_fields={"membership_expiry": (today + timedelta(days=days)).isoformat()},
                           opted_out=False, whatsapp_opt_in=True, opt_in_source="qa_seed", opt_in_at=now - timedelta(days=200)))

        # Approved UTILITY templates for the two UTILITY plays (the marketing one, qa_offer, is already approved).
        db.add(WhatsAppTemplate(tenant_id=tid, account_id=acct.id, name="payment_reminder", language="en", category="UTILITY",
                                body="Hi {{1}}, your payment of {{2}} is still pending: {{3}}", body_examples=["Asha", "Rs 900", "https://rzp.io/x"],
                                status="approved", meta_template_id="meta_premium_utility_1"))
        db.add(WhatsAppTemplate(tenant_id=tid, account_id=acct.id, name="renewal_notice", language="en", category="UTILITY",
                                body="Hi {{1}}, your membership renews on {{2}}.", body_examples=["Asha", "20 Dec"],
                                status="approved", meta_template_id="meta_premium_utility_2"))

        tenant.settings = {**(tenant.settings or {}), TAG: True}
        db.commit()
    print("Phase 3A QA rows added to the premium workspace (QA database only).")


if __name__ == "__main__":
    main()
