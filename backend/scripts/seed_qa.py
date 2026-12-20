"""Seed a QA workspace per plan (free, starter, growth, pro, premium) for browser QA.

SAFETY: this only runs against the QA database `wa_qa` on localhost:55433. It refuses any other URL, including the dev database.
It calls the running backend (QA_API, default http://localhost:8000) only to register owners through the real signup endpoint.
Meta, WhatsApp and AI are never called: the WhatsApp account is a stored placeholder, and the broadcast is a finished record.

Usage (from backend/, with the QA backend running against wa_qa):
  $env:DATABASE_URL="postgresql://postgres:postgres@localhost:55433/wa_qa"
  $env:DATABASE_URL_SYNC="postgresql+psycopg://postgres:postgres@localhost:55433/wa_qa"
  .venv\\Scripts\\python.exe scripts\\seed_qa.py
"""

from __future__ import annotations

import os
import secrets
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

QA_URL = "postgresql://postgres:postgres@localhost:55433/wa_qa"
QA_API = os.environ.get("QA_API", "http://localhost:8000")
PASSWORD = "QaPass!2026secure"  # QA database only
PLANS = ["free", "starter", "growth", "pro", "premium"]


def guard() -> str:
    url = os.environ.get("DATABASE_URL", "")
    parts = urlsplit(url)
    if parts.hostname != "localhost" or parts.port != 55433 or parts.path.lstrip("/") != "wa_qa":
        sys.exit("REFUSED: DATABASE_URL must be postgresql://...@localhost:55433/wa_qa (the QA database). Nothing was changed.")
    return url


def main() -> None:
    guard()
    from app.core.crypto import encrypt
    from app.models.broadcast import Broadcast, BroadcastRecipient
    from app.models.billing import PaymentLink
    from app.models.pipeline import Deal, PipelineStage
    from app.models.contact import Contact
    from app.models.conversation import Conversation, Message
    from app.models.tenant import Tenant, TenantMembership, User
    from app.models.template import WhatsAppTemplate
    from app.models.whatsapp_account import WhatsAppAccount

    engine = create_engine(os.environ.get("DATABASE_URL_SYNC") or QA_URL.replace("postgresql://", "postgresql+psycopg://"))
    now = datetime.now(timezone.utc)
    report = []
    with httpx.Client(base_url=QA_API, timeout=20) as api:
        for plan in PLANS:
            email = f"qa-{plan}@qa.example.com"
            r = api.post("/api/auth/register", json={"company_name": f"QA {plan.title()} Co", "full_name": f"QA {plan.title()} Owner",
                                                     "email": email, "password": PASSWORD})
            if r.status_code not in (201, 409):
                sys.exit(f"register failed for {plan}: {r.status_code} {r.text[:200]}")
            with Session(engine) as db:
                user = db.execute(select(User).where(User.email == email)).scalar_one()
                mem = db.execute(select(TenantMembership).where(TenantMembership.user_id == user.id)).scalars().first()
                tenant = db.get(Tenant, mem.tenant_id)
                tenant.plan_id = plan
                if (tenant.settings or {}).get("qa_seeded"):
                    db.commit()
                    report.append(f"{plan}: already seeded ({email})")
                    continue
                tid = tenant.id
                acct = WhatsAppAccount(tenant_id=tid, waba_id=f"9{secrets.randbelow(10**11):011d}", phone_number_id=f"1{secrets.randbelow(10**11):011d}",
                                       display_phone_number="+91 90000 00001", verified_name=f"QA {plan.title()}", access_token_enc=encrypt("qa-placeholder-token"),
                                       webhook_key=f"qa{uuid.uuid4().hex[:20]}", verify_token=uuid.uuid4().hex, connection_type="manual", status="connected")
                db.add(acct)
                db.flush()
                stage = db.execute(select(PipelineStage).where(PipelineStage.tenant_id == tid).order_by(PipelineStage.position)).scalars().first()
                if stage is None:
                    stage = PipelineStage(tenant_id=tid, name="New lead", position=0, color="#6366f1", kind="open", probability=10)
                    db.add(stage)
                    db.flush()
                contacts = []
                for i in range(6):
                    if i == 5:
                        opt = dict(opted_out=True, opted_out_at=now, whatsapp_opt_in=False)
                    elif i < 3:
                        opt = dict(opted_out=False, whatsapp_opt_in=True, opt_in_source="qa_seed", opt_in_at=now)
                    else:
                        opt = dict(opted_out=False, whatsapp_opt_in=None)
                    c = Contact(tenant_id=tid, name=f"QA Customer {i + 1}", phone=f"919900000{PLANS.index(plan)}{i:02d}",
                                tags=["hot-lead"] if i == 0 else [], source="qa_seed",
                                last_contacted_at=now - timedelta(days=200 + i) if i < 3 else now - timedelta(days=5 * i), **opt)  # first three are not seen in 180+ days
                    db.add(c)
                    contacts.append(c)
                db.flush()
                for idx, c in enumerate(contacts[:3]):
                    conv = Conversation(tenant_id=tid, account_id=acct.id, contact_id=c.id, status="open", inbox_status="bot", unread_count=1 if idx == 0 else 0,
                                        last_inbound_at=now - timedelta(hours=2 + idx), last_message_at=now - timedelta(hours=1 + idx),
                                        last_message_preview="Is the 2BHK still available?")
                    db.add(conv)
                    db.flush()
                    db.add(Message(tenant_id=tid, conversation_id=conv.id, direction="in", type="text", body="Is the 2BHK still available?",
                                   status="received", created_at=now - timedelta(hours=2 + idx)))
                    db.add(Message(tenant_id=tid, conversation_id=conv.id, direction="out", type="text", body="Yes! Want the floor plan?",
                                   status="delivered", sender_type="ai", created_at=now - timedelta(hours=1 + idx)))
                    # imported-history style messages (past 180 days) for onboarding
                    for d in range(1, 6):
                        db.add(Message(tenant_id=tid, conversation_id=conv.id, direction="in", type="text",
                                       body=f"Do you have a haircut slot on day {d}?", status="received", created_at=now - timedelta(days=d * 9)))
                        db.add(Message(tenant_id=tid, conversation_id=conv.id, direction="out", type="text",
                                       body="Yes, we have slots in the afternoon.", status="delivered", sender_type="user", created_at=now - timedelta(days=d * 9, hours=-1)))
                for i, c in enumerate(contacts[:3]):
                    db.add(Deal(tenant_id=tid, contact_id=c.id, stage_id=stage.id, title=f"QA deal {i + 1}", value=1000 * (i + 1), currency="INR",
                                status="open", source="qa_seed"))
                db.add(PaymentLink(tenant_id=tid, contact_id=contacts[0].id, razorpay_link_id=f"plink_qa_{plan}_paid", reference_id=f"qa-{plan}-1",
                                   short_url="https://rzp.io/qa-paid", amount=1500, currency="INR", description="Consultation", status="paid",
                                   paid_at=now - timedelta(days=1), source="flow"))
                db.add(PaymentLink(tenant_id=tid, contact_id=contacts[1].id, razorpay_link_id=f"plink_qa_{plan}_unpaid", reference_id=f"qa-{plan}-2",
                                   short_url="https://rzp.io/qa-unpaid", amount=900, currency="INR", description="Deposit", status="created",
                                   source="broadcast", created_at=now - timedelta(days=30)))  # older than the 14-day poll window: no live Razorpay polling in QA
                approved = WhatsAppTemplate(tenant_id=tid, account_id=acct.id, name="qa_offer", language="en", category="MARKETING",
                                            body="Hi {{1}}, enjoy {{2}} off this week!", body_examples=["Asha", "10%"], status="approved",
                                            meta_template_id=f"meta_{plan}_1")
                rejected = WhatsAppTemplate(tenant_id=tid, account_id=acct.id, name="qa_rejected", language="en", category="MARKETING",
                                            body="Hi {{1}}, guaranteed returns!", body_examples=["Asha"], status="rejected",
                                            meta_rejection_reason="Prohibited wording")
                db.add_all([approved, rejected])
                db.flush()
                b = Broadcast(tenant_id=tid, template_id=approved.id, account_id=acct.id, name="QA Diwali offer", status="completed",
                              audience={"type": "all_contacts"}, variable_mapping={}, total_recipients=5, sent=5, delivered=4, read=2, replied=1,
                              failed=1, started_at=now - timedelta(days=2), completed_at=now - timedelta(days=2))
                db.add(b)
                db.flush()
                for i, c in enumerate(contacts[:5]):
                    st = ["read", "read", "delivered", "delivered", "failed"][i]
                    db.add(BroadcastRecipient(tenant_id=tid, broadcast_id=b.id, contact_id=c.id, phone=c.phone, status=st,
                                              error="Recipient not on WhatsApp" if st == "failed" else None))
                tenant.settings = {**(tenant.settings or {}), "qa_seeded": True}
                db.commit()
                report.append(f"{plan}: seeded {email} (tenant {tid})")
    for line in report:
        print(line)
    print(f"Owner login for every plan: password '{PASSWORD}' (QA database only)")


if __name__ == "__main__":
    main()
