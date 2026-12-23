"""Phase 2D QA helper: sends a signed Meta 'message_template_status_update' webhook to the QA backend (localhost:8000).

Usage (from backend/, with the QA environment set):  python ../qa/send_template_status.py "QA Pro Co" come_back_offer APPROVED
Refuses to run unless DATABASE_URL is the QA database (localhost:55433/wa_qa). Signs with the account's own app secret, the same
way Meta does, so the real webhook path (signature check, de-duplication, status update, onboarding follow-up) runs.
"""
import json
import hashlib
import hmac
import os
import sys
import uuid
from urllib.parse import urlparse

import httpx
import psycopg

url = os.environ.get("DATABASE_URL", "")
parts = urlparse(url)
if parts.hostname != "localhost" or parts.port != 55433 or parts.path.lstrip("/") != "wa_qa":
    sys.exit("REFUSED: DATABASE_URL must be the QA database (localhost:55433/wa_qa).")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
from app.core.config import get_settings  # noqa: E402
from app.core.crypto import decrypt  # noqa: E402

tenant_name, template, event = sys.argv[1], sys.argv[2], sys.argv[3].upper()
dsn = url.replace("postgresql://", "postgresql://")
with psycopg.connect(dsn.replace("postgresql://", "postgresql://")) as conn:
    row = conn.execute(
        "select a.webhook_key, a.waba_id, a.app_secret_enc from whatsapp_accounts a join tenants t on t.id = a.tenant_id "
        "where t.name = %s and a.status <> 'disconnected' order by a.created_at limit 1", (tenant_name,)).fetchone()
if row is None:
    sys.exit(f"no WhatsApp account for {tenant_name}")
key, waba_id, enc = row
secret = decrypt(enc) if enc else get_settings().meta_app_secret

payload = {"object": "whatsapp_business_account", "entry": [{"id": waba_id, "changes": [{"field": "message_template_status_update", "value": {
    "event": event, "message_template_id": f"m_{template}_{uuid.uuid4().hex[:10]}", "message_template_name": template, "message_template_language": "en"}}]}]}
raw = json.dumps(payload).encode()
sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
r = httpx.post(f"http://localhost:8000/api/webhooks/whatsapp/{key}", content=raw,
               headers={"content-type": "application/json", "x-hub-signature-256": sig}, timeout=30)
print(json.dumps({"status": r.status_code, "body": r.text[:200], "template": template, "event": event}))
