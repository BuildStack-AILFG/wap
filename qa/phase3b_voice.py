"""Phase 3B QA helper: post a signed inbound voice note to the premium QA workspace (mock Meta only).

Usage (from qa/, with the backend running and the QA database variables set). The backend URL comes from QA_API_URL
(default http://127.0.0.1:8000), so the script works with any QA port:
  python phase3b_voice.py "<customer name>" "<wa id>" "<media id>"

Safety: only the QA database wa_qa on localhost:55433 (it refuses anything else). The media id must start with qa_voice; the
fake Meta server on 127.0.0.1:8099 serves that clip. No real Meta, WhatsApp or AI provider is called. No password is used here.
"""

import hashlib
import hmac
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from sqlalchemy import create_engine, text

QA_URL = "postgresql+psycopg://postgres:postgres@localhost:55433/wa_qa"
OWNER = "qa-premium@qa.example.com"
APP_SECRET = os.environ.get("META_APP_SECRET", "qa-only-app-secret")


def guard() -> None:
    url = os.environ.get("DATABASE_URL_SYNC") or QA_URL
    parts = urlsplit(url.replace("postgresql+psycopg://", "postgresql://"))
    if parts.hostname != "localhost" or parts.port != 55433 or parts.path.lstrip("/") != "wa_qa":
        sys.exit("REFUSED: only the QA database wa_qa on localhost:55433 is allowed.")


def main() -> None:
    if len(sys.argv) != 4 or not (sys.argv[3].startswith("qa_voice") or sys.argv[3].startswith("text:")):
        sys.exit('usage: phase3b_voice.py "<name>" "<wa id>" "<media id starting qa_voice, or text:<message>>"')
    name, wa_id, media_id = sys.argv[1], sys.argv[2], sys.argv[3]
    guard()
    engine = create_engine(os.environ.get("DATABASE_URL_SYNC") or QA_URL)
    with engine.connect() as conn:
        row = conn.execute(text(
            """select a.phone_number_id, a.webhook_key from whatsapp_accounts a
               join tenant_memberships m on m.tenant_id = a.tenant_id
               join users u on u.id = m.user_id where u.email = :e limit 1"""), {"e": OWNER}).one()
    phone_number_id, webhook_key = row
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{"id": "qa_waba", "changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp",
            "metadata": {"display_phone_number": "+91 90000 00001", "phone_number_id": phone_number_id},
            "contacts": [{"profile": {"name": name}, "wa_id": wa_id}],
            "messages": [{"from": wa_id, "id": f"wamid.QAVOICE{int(time.time())}", "timestamp": str(int(time.time())),
                          **({"type": "text", "text": {"body": media_id[5:]}} if media_id.startswith("text:") else
                             {"type": "audio", "audio": {"id": media_id, "mime_type": "audio/ogg; codecs=opus", "voice": True}})}],
        }}]}],
    }
    raw = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(APP_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    api = os.environ.get("QA_API_URL", "http://127.0.0.1:8000").rstrip("/")
    resp = httpx.post(f"{api}/api/webhooks/whatsapp/{webhook_key}", content=raw,
                      headers={"content-type": "application/json", "x-hub-signature-256": sig}, timeout=30)
    print(f"webhook status {resp.status_code}")


if __name__ == "__main__":
    main()
