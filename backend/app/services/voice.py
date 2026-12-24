"""Voice notes (Phase 3B): listen to a customer's audio message and turn it into text for the rest of the pipeline.

Rules (docs/PHASE3B.md has the full description):
- Only for workspaces whose plan includes `voice_notes`. Everyone else keeps the old behaviour: no download, no transcript.
- Limits: at most 2 minutes and 16 MB. Longer or bigger notes get a polite text reply asking for text or a shorter note.
- Quota `voice_minutes_per_month` (pro 300, premium 1000, others 0). Over quota: no transcription, the owner is notified
  through the outbound webhook `voice_quota_exceeded`, the conversation gets the `voice-limit` label, and the customer is asked to type.
- Transcription: the workspace's own OpenAI or Groq key first (BYOK), otherwise the platform STT key. Languages are
  auto-detected unless the workspace sets `voice.language` to "hi" or "en".
- The audio is only held in memory. It is never written to disk or to the database. The message keeps its media id as before.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import get_settings
from app.models.conversation import Conversation, Message
from app.models.contact import Contact
from app.models.tenant import Tenant
from app.models.whatsapp_account import WhatsAppAccount
from app.services import entitlements, outbound_webhooks, quotas
from app.services.ai import agent as ai_agent
from app.services.whatsapp import messaging
from app.services.whatsapp.graph import GraphError

log = logging.getLogger(__name__)

FEATURE = "voice_notes"
QUOTA = "voice_minutes_per_month"
MAX_SECONDS = 120
MAX_BYTES = 16 * 1024 * 1024
STT_PROVIDERS = ("openai", "groq")

TOO_LONG_TEXT = "That voice note is a little long for us. Could you send a shorter one (under 2 minutes), or type your message?"
TOO_BIG_TEXT = "That voice note file is too big for us to listen to. Could you send a shorter one, or type your message?"
OVER_QUOTA_TEXT = "Sorry, we can't listen to voice notes right now. Could you type your message? We'll reply here."
FAILED_TEXT = "We couldn't make out that voice note. Could you type your message?"

REFUSALS = {"voice_too_long", "voice_too_big", "voice_quota", "voice_failed"}


class SttError(Exception):
    """The speech-to-text provider failed or returned nothing usable."""


@dataclass
class Transcript:
    text: str
    lang: str | None
    duration: float | None  # seconds, as the provider measured them


def ogg_duration_seconds(data: bytes) -> float | None:
    """Duration of an Ogg Opus file (WhatsApp voice notes), read from the last page's granule position (48 kHz samples).

    Returns None when the bytes are not Ogg, so the caller falls back to the duration the provider reports.
    """
    if not data.startswith(b"OggS"):
        return None
    idx = data.rfind(b"OggS")
    if idx < 0 or idx + 14 > len(data):
        return None
    granule = int.from_bytes(data[idx + 6: idx + 14], "little", signed=False)
    if granule == 0xFFFFFFFFFFFFFFFF:  # "no packet ends on this page" marker
        return None
    return granule / 48000


def normalize_lang(raw: str | None) -> str | None:
    """Whisper reports full names ("hindi", "english"); store the two-letter code we show in the inbox."""
    if not raw:
        return None
    code = {"hindi": "hi", "english": "en"}.get(raw.strip().lower(), raw.strip().lower())
    return code[:16]


def _month_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def seconds_used_this_month(tenant: Tenant) -> float:
    return float(((tenant.settings or {}).get("voice_usage") or {}).get(_month_key(), 0.0))


def _charge(tenant: Tenant, seconds: float) -> None:
    used = seconds_used_this_month(tenant) + seconds
    tenant.settings = {**(tenant.settings or {}), "voice_usage": {_month_key(): round(used, 2)}}  # keep only the current month
    flag_modified(tenant, "settings")


def choose_stt(tenant: Tenant) -> tuple[str, str, bool, str]:
    """(provider, api key, own key?, model). The workspace's OpenAI or Groq key wins; otherwise the platform STT key."""
    s = get_settings()
    try:
        conn = ai_agent.connection(tenant)
        if conn.own and conn.provider in STT_PROVIDERS:
            model = s.stt_groq_model if conn.provider == "groq" else s.stt_openai_model
            return conn.provider, conn.key, True, model
    except ai_agent.AIUnavailable:
        pass
    if s.stt_platform_api_key and s.stt_platform_provider in STT_PROVIDERS:
        provider = s.stt_platform_provider
        model = s.stt_groq_model if provider == "groq" else s.stt_openai_model
        return provider, s.stt_platform_api_key, False, model
    raise SttError("No speech-to-text key is configured for this workspace.")


async def transcribe(provider: str, api_key: str, audio: bytes, mime: str, *, model: str, language: str | None = None) -> Transcript:
    """One speech-to-text call (OpenAI or Groq Whisper, OpenAI-compatible API). Tests replace this function."""
    s = get_settings()
    base = s.openai_api_base if provider == "openai" else s.groq_api_base
    url = f"{base.rstrip('/')}/v1/audio/transcriptions"
    data = {"model": model, "response_format": "verbose_json"}
    if language:
        data["language"] = language  # no hint means auto-detect
    files = {"file": ("voice-note.ogg", audio, mime or "audio/ogg")}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=10.0)) as http:
            resp = await http.post(url, data=data, files=files, headers={"Authorization": f"Bearer {api_key}"})
    except httpx.HTTPError as exc:
        raise SttError(f"Speech-to-text unreachable: {exc.__class__.__name__}") from exc
    if resp.status_code >= 400:
        raise SttError(f"Speech-to-text error {resp.status_code}")
    body = resp.json()
    duration = body.get("duration")
    return Transcript(text=str(body.get("text") or "").strip(), lang=normalize_lang(body.get("language")),
                      duration=float(duration) if isinstance(duration, (int, float)) else None)


async def _reply(db: AsyncSession, account: WhatsAppAccount, conv: Conversation, contact: Contact, text: str, marker: str) -> None:
    try:
        await messaging.send_message(db, account, conv, contact, kind="text", text=text, sender_type="bot",
                                     extra_payload={"auto": marker}, strict=False)
    except messaging.SendBlocked as exc:
        log.info("voice reply '%s' blocked: %s", marker, exc.message)


async def handle_inbound(db: AsyncSession, tenant: Tenant, account: WhatsAppAccount, conv: Conversation, contact: Contact, msg: Message) -> str | None:
    """Returns None when voice notes do not apply (not audio, feature off): the message is handled exactly as before.
    Returns "voice_transcribed" when msg.transcript is set, or one of REFUSALS after the customer has been answered."""
    if msg.type != "audio" or not msg.media_id:
        return None
    if not await entitlements.has_feature(db, tenant, FEATURE):
        return None

    try:
        audio, _mime = await messaging.client_for(account).download_media(msg.media_id)
    except GraphError as exc:
        log.info("voice note download failed for message %s: %s", msg.id, exc.message)
        await _reply(db, account, conv, contact, FAILED_TEXT, "voice_failed")
        return "voice_failed"
    if len(audio) > MAX_BYTES:
        await _reply(db, account, conv, contact, TOO_BIG_TEXT, "voice_too_big")
        return "voice_too_big"
    est = ogg_duration_seconds(audio)
    if est is not None and est > MAX_SECONDS:
        await _reply(db, account, conv, contact, TOO_LONG_TEXT, "voice_too_long")
        return "voice_too_long"

    limit_min = (await quotas.quotas_for(db, tenant.id)).get(QUOTA) or 0
    used = seconds_used_this_month(tenant)
    if limit_min <= 0 or used + (est or 0) > limit_min * 60:
        await _reply(db, account, conv, contact, OVER_QUOTA_TEXT, "voice_quota")
        conv.labels = sorted({*(conv.labels or []), "voice-limit"})
        await outbound_webhooks.emit(tenant.id, "voice_quota_exceeded", {"conversation_id": str(conv.id), "contact_id": str(contact.id), "month_seconds_used": round(used, 1)})
        await db.commit()
        return "voice_quota"

    try:
        provider, key, own, model = choose_stt(tenant)
        lang_hint = (tenant.settings or {}).get("voice", {}).get("language")
        result = await transcribe(provider, key, audio, _mime, model=model, language=lang_hint if lang_hint in ("hi", "en") else None)
    except (SttError, ai_agent.AIUnavailable) as exc:
        log.info("voice transcription skipped for message %s: %s", msg.id, exc)
        await _reply(db, account, conv, contact, FAILED_TEXT, "voice_failed")
        await db.commit()
        return "voice_failed"

    seconds = result.duration if result.duration is not None else (est or 0.0)
    if seconds > MAX_SECONDS:
        await _reply(db, account, conv, contact, TOO_LONG_TEXT, "voice_too_long")
        await db.commit()
        return "voice_too_long"
    _charge(tenant, math.ceil(seconds * 10) / 10)
    if not result.text:
        await _reply(db, account, conv, contact, FAILED_TEXT, "voice_failed")
        await db.commit()
        return "voice_failed"

    msg.transcript = result.text
    msg.transcript_lang = result.lang
    msg.payload = {**(msg.payload or {}), "voice": {"seconds": round(seconds, 1), "provider": provider, "own_key": own}}
    flag_modified(msg, "payload")
    await db.commit()
    return "voice_transcribed"
