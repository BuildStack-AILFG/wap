"""Inputs for onboarding: website text (server-side fetch with limits), past-chat sample (consent-gated and masked),
and price-list uploads (CSV or PDF text). Nothing here stores raw chat text."""

from __future__ import annotations

import csv
import io
import re
import uuid
from datetime import datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.contact import Contact
from app.models.conversation import Conversation, Message
from app.services.onboarding import LOOKBACK_DAYS, SAMPLE_LIMIT, OnboardingError

FETCH_TIMEOUT_SECONDS = 5.0
FETCH_MAX_BYTES = 300_000
FETCH_MAX_REDIRECTS = 3
TEXT_MAX_CHARS = 6000
UPLOAD_MAX_BYTES = 200_000
UPLOAD_MAX_ROWS = 500
PDF_MAX_BYTES = 2_000_000
PDF_MAX_PAGES = 10
PDF_MIN_TEXT_CHARS = 40
LOGIN_HINTS = ("/login", "/signin", "/sign-in", "/account", "/admin", "/wp-admin", "/auth")

PHONE_RE = re.compile(r"\+?\d[\d\s\-()]{6,}\d")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


# ---- URL and website ----------------------------------------------------------------------------------------------------

def validate_url(raw: str | None) -> str | None:
    """Only http(s) URLs with a host and no login details. Returns the cleaned URL, or None when none was given."""
    if not raw or not raw.strip():
        return None
    url = raw.strip()
    if "://" in url and not url.lower().startswith(("http://", "https://")):
        raise OnboardingError("Enter a website address such as https://yourbusiness.com (no login details).")
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
        raise OnboardingError("Enter a website address such as https://yourbusiness.com (no login details).")
    if any(h in parts.path.lower() for h in LOGIN_HINTS):
        raise OnboardingError("That looks like a login page. Enter your public website's home page instead.")
    return url


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skip = 0
        self.has_password = False

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "svg"}:
            self.skip += 1
        if tag == "input" and dict(attrs).get("type", "").lower() == "password":
            self.has_password = True

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "svg"} and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.parts.append(data.strip())


async def fetch_website(url: str, *, client: httpx.AsyncClient | None = None) -> str:
    """Fetch one public page as text. Same host only, HTML only, size and time capped, login pages refused.
    Raises OnboardingError with a readable reason. `client` is injected by tests."""
    origin = urlsplit(url).hostname
    own = client is None
    http = client or httpx.AsyncClient(timeout=FETCH_TIMEOUT_SECONDS, follow_redirects=False,
                                       headers={"User-Agent": "TalkForGrow-Onboarding/1.0"})
    try:
        current = url
        for _ in range(FETCH_MAX_REDIRECTS + 1):
            try:
                async with http.stream("GET", current) as resp:
                    if resp.is_redirect:
                        nxt = urljoin(current, resp.headers.get("location", ""))
                        if urlsplit(nxt).hostname != origin:
                            raise OnboardingError("The website redirects to another domain, so it can't be read.")
                        current = nxt
                        continue
                    if resp.status_code >= 400:
                        raise OnboardingError(f"The website answered with an error ({resp.status_code}).")
                    ctype = resp.headers.get("content-type", "").lower()
                    if not ctype.startswith("text/html"):
                        raise OnboardingError("The website is not an HTML page, so it can't be read.")
                    body = bytearray()
                    async for chunk in resp.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > FETCH_MAX_BYTES:
                            raise OnboardingError("The website page is too large to read.")
                    break
            except httpx.TimeoutException as exc:
                raise OnboardingError("The website took too long to answer.") from exc
            except httpx.HTTPError as exc:
                raise OnboardingError("The website could not be reached.") from exc
        else:
            raise OnboardingError("The website redirects too many times.")
    finally:
        if own:
            await http.aclose()

    parser = _TextParser()
    parser.feed(body.decode("utf-8", errors="replace"))
    if parser.has_password:
        raise OnboardingError("That page has a password box, so it looks like a login page. Use your public home page.")
    text = " ".join(parser.parts)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:TEXT_MAX_CHARS]


# ---- masking -------------------------------------------------------------------------------------------------------------

def mask_text(text: str, names: list[str] | None = None) -> str:
    """Replace phone numbers and emails with placeholders, and known customer names with [customer]."""
    out = EMAIL_RE.sub("[email]", text or "")
    out = PHONE_RE.sub("[number]", out)
    for name in sorted({n.strip() for n in (names or []) if n and len(n.strip()) >= 2}, key=len, reverse=True):
        out = re.sub(re.escape(name), "[customer]", out, flags=re.IGNORECASE)
    return out


# ---- past chats (consent-gated) ------------------------------------------------------------------------------------------

async def sample_messages(db: AsyncSession, tenant_id: uuid.UUID, *, consent: bool, now: datetime, limit: int = SAMPLE_LIMIT) -> list[str]:
    """Masked lines from the last 180 days, most recent first, at most `limit`. Without consent this returns before any
    message row is read. Lines are prefixed 'Customer:' or 'Business:' and contain no phone numbers or customer names."""
    if not consent:
        return []
    since = now - timedelta(days=LOOKBACK_DAYS)
    rows = (await db.execute(
        select(Message.direction, Message.body, Contact.name)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(Contact, Contact.id == Conversation.contact_id)
        .where(Message.tenant_id == tenant_id, Message.body.is_not(None), Message.created_at >= since)
        .order_by(Message.created_at.desc()).limit(limit)
    )).all()
    lines: list[str] = []
    for direction, body, name in rows:
        text = mask_text((body or "").strip(), [name or ""])[:300]
        if text:
            lines.append(f"{'Customer' if direction == 'in' else 'Business'}: {text}")
    return lines


# ---- uploads -------------------------------------------------------------------------------------------------------------

def parse_price_upload(filename: str, data: bytes) -> list[str]:
    """Price list rows as 'item: price' text. CSV (200 KB, 500 rows) or PDF (2 MB, 10 pages, text only)."""
    name = (filename or "").lower()
    if name.endswith(".csv"):
        if len(data) > UPLOAD_MAX_BYTES:
            raise OnboardingError("The price list is too large (200 KB limit).")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise OnboardingError("The CSV file must be saved as UTF-8.") from exc
        rows = list(csv.reader(io.StringIO(text)))[:UPLOAD_MAX_ROWS + 1]
        if len(rows) < 2:
            raise OnboardingError("The CSV needs a header row and at least one price row.")
        out = []
        for row in rows[1:]:
            if len(row) >= 2 and row[0].strip() and row[1].strip():
                out.append(f"{row[0].strip()[:120]}: {row[1].strip()[:60]}")
        if not out:
            raise OnboardingError("No rows with an item and a price were found in the CSV.")
        return out
    if name.endswith(".pdf"):
        return _parse_pdf(data)
    raise OnboardingError("Only CSV or PDF files can be uploaded as a price list.")


def _parse_pdf(data: bytes) -> list[str]:
    if len(data) > PDF_MAX_BYTES:
        raise OnboardingError("The PDF is too large (2 MB limit).")
    if not data.startswith(b"%PDF"):
        raise OnboardingError("That file is not a valid PDF.")
    import pypdf  # pinned in requirements.txt
    from pypdf.errors import PdfReadError
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
    except PdfReadError as exc:
        raise OnboardingError("That PDF could not be opened. Export it again, or upload a CSV instead.") from exc
    if reader.is_encrypted:
        raise OnboardingError("Password-protected PDFs can't be read. Remove the password and upload again.")
    if len(reader.pages) > PDF_MAX_PAGES:
        raise OnboardingError(f"The PDF has {len(reader.pages)} pages; the limit is {PDF_MAX_PAGES}.")
    try:
        text = "\n".join((page.extract_text() or "") for page in reader.pages)[:TEXT_MAX_CHARS]
    except Exception as exc:  # noqa: BLE001 — a malformed PDF must give a clear message, not a crash
        raise OnboardingError("The text in that PDF could not be read. Upload a CSV instead.") from exc
    if len(text.strip()) < PDF_MIN_TEXT_CHARS:
        raise OnboardingError("No readable text was found. This looks like a scanned PDF; upload a CSV or a PDF with text.")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return lines[:UPLOAD_MAX_ROWS]
