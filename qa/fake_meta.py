"""Local stand-in for the Meta Graph API and the AI provider, used only by the Phase 2C QA stack. Listens on 127.0.0.1:8099 and logs every call.
Nothing here talks to Meta. Templates are approved as soon as they are submitted, so the QA flow can reach 'pending approval'."""
import ast
import json
import re
import sys
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

LOG = Path(__file__).with_name("fake_meta.log")


def ogg_clip(seconds: int) -> bytes:
    """A minimal Ogg page whose last granule position says how long the clip is (48 kHz Opus). Enough for the duration check."""
    import struct
    granule = 48000 * seconds
    header = b"OggS" + bytes([0, 0]) + struct.pack("<q", granule) + struct.pack("<I", 1) + struct.pack("<I", 0) + struct.pack("<I", 0) + bytes([0])
    return header


class H(BaseHTTPRequestHandler):
    def _send(self, body: dict, code: int = 200):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _log(self, method: str, body: bytes = b""):
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now(timezone.utc).isoformat()} {method} {self.path} {body[:200].decode('utf-8', 'replace')}\n")

    def do_GET(self):
        self._log("GET")
        if "/lookaside/" in self.path:  # Phase 3B: voice-note media bytes (a short Ogg/Opus clip, 5 seconds)
            raw = ogg_clip(5)
            self.send_response(200)
            self.send_header("content-type", "audio/ogg")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        last = self.path.rstrip("/").rsplit("/", 1)[-1]
        if last.startswith("qa_voice"):  # Phase 3B: Graph media lookup returns a download URL on this same mock host
            return self._send({"url": f"http://127.0.0.1:8099/lookaside/{last}.ogg", "mime_type": "audio/ogg", "id": last})
        if "message_templates" in self.path:
            return self._send({"data": []})
        return self._send({"id": "qa_phone", "display_phone_number": "+91 90000 00001", "verified_name": "QA Business",
                           "quality_rating": "GREEN", "messaging_limit": {"tier": "TIER_1K"}, "name_status": "APPROVED"})

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(n)
        self._log("POST", body)
        if "/v1/audio/transcriptions" in self.path:  # Phase 3B: mocked speech-to-text (OpenAI-compatible shape)
            text = "Do you have the Saturday batch timings?"
            return self._send({"text": text, "language": "english", "duration": 5.0})
        if "/v1/messages" in self.path:  # mocked AI provider (Anthropic shape)
            text_in = body.decode("utf-8", "replace")
            m = re.search(r"topics: (\[.*?\])\.", text_in)
            if "FAQ answers" in text_in and m:  # Phase 2D: FAQ drafts must be JSON, or the drafting path always fails in QA
                topics = ast.literal_eval(m.group(1))
                text = json.dumps({"faq": {t: f"QA mock answer for {t}." for t in topics}})
            elif "template" in text_in.lower():
                text = json.dumps({"name": "qa_ai_draft", "category": "UTILITY", "language": "en",
                                   "body": "Hi {{1}}, we are open this Saturday. Reply to book a slot.", "body_examples": ["Asha"], "footer": ""})
            elif "refund" in text_in.lower():  # Phase 3B: an unsure answer, so the AI coach has a real question to report
                text = "I don't know the refund policy for that, I'm not sure. Our team will confirm."
            else:
                text = "QA mock AI reply: happy to help, would you like to book a slot?"
            return self._send({"content": [{"type": "text", "text": text}],
                               "usage": {"input_tokens": 10, "output_tokens": 12}, "stop_reason": "end_turn"})
        if "message_templates" in self.path:
            return self._send({"id": f"meta_tpl_{uuid.uuid4().hex[:10]}", "status": "APPROVED", "category": "MARKETING"})
        if "messages" in self.path:
            return self._send({"messaging_product": "whatsapp", "messages": [{"id": f"wamid.QA{uuid.uuid4().hex[:16]}"}]})
        return self._send({"success": True})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print("fake meta on 127.0.0.1:8099", file=sys.stderr)
    HTTPServer(("127.0.0.1", 8099), H).serve_forever()
