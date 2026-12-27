"""Phase 3B Part 1: voice notes. Speech-to-text, the media download and the AI call are all mocked (frozen clock, fake Meta)."""

from __future__ import annotations

import struct
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy import select

from app.core.crypto import encrypt
from app.models.conversation import Conversation, Message
from app.models.tenant import Tenant
from app.services import outbound_webhooks, voice
from app.services.ai import agent as ai_agent
from app.services.automation import dispatcher
from tests.conftest import db_session
from tests.test_automation import _enable_ai, fake_llm, texts
from tests.test_plans_admin import set_plan


def ogg_opus(seconds: float, size: int = 200) -> bytes:
    """A minimal Ogg page whose granule position says how long the Opus audio is (48 kHz)."""
    granule = int(seconds * 48000)
    header = b"OggS" + b"\x00\x02" + struct.pack("<Q", granule) + b"\x00" * 12
    return header + b"\x00" * max(0, size - len(header))


def stt(monkeypatch, text="How long is delivery?", lang="english", duration=5.0, fail=False):
    calls: list[dict] = []

    async def fake(provider, api_key, audio, mime, *, model, language=None):
        calls.append({"provider": provider, "key": api_key, "model": model, "language": language, "bytes": len(audio)})
        if fail:
            raise voice.SttError("provider down")
        return voice.Transcript(text=text, lang=voice.normalize_lang(lang), duration=duration)

    monkeypatch.setattr(voice, "transcribe", fake)
    monkeypatch.setattr(voice, "choose_stt", lambda tenant: ("openai", "platform-test-key", False, "whisper-1"))
    return calls


def audio_in(wsa, meta, media_id: str, data: bytes, mime: str = "audio/ogg; codecs=opus"):
    meta.media[media_id] = (data, mime)
    return wsa.inbound(msg_type="audio", extra={"audio": {"id": media_id, "mime_type": mime}}, from_="919811114444")


async def _last_in(ws) -> Message:
    async with await db_session() as db:
        return (await db.execute(select(Message).where(Message.tenant_id == ws.tenant_id, Message.direction == "in", Message.type == "audio")
                                 .order_by(Message.created_at.desc()).limit(1))).scalar_one()


# ---- pure helpers -------------------------------------------------------------------------------------------------------

def test_ogg_duration_reads_the_last_granule_position():
    assert abs(voice.ogg_duration_seconds(ogg_opus(42.5)) - 42.5) < 1e-6
    assert voice.ogg_duration_seconds(b"ID3 not ogg") is None


def test_language_names_map_to_codes():
    assert voice.normalize_lang("Hindi") == "hi"
    assert voice.normalize_lang("english") == "en"
    assert voice.normalize_lang("") is None


# ---- happy path and the agent -------------------------------------------------------------------------------------------

async def test_voice_note_is_transcribed_stored_and_answered_by_the_agent(wsa, meta, monkeypatch):
    await set_plan(wsa, "pro")
    await _enable_ai(wsa)
    fake_llm(monkeypatch, reply="Delivery takes 2 to 3 days.")
    calls = stt(monkeypatch, text="How long is delivery?", lang="english", duration=5.0)
    await audio_in(wsa, meta, "mediaVoice1", ogg_opus(5))
    msg = await _last_in(wsa)
    assert msg.transcript == "How long is delivery?"
    assert msg.transcript_lang == "en"
    assert msg.payload["voice"]["seconds"] == 5.0
    assert len(calls) == 1 and calls[0]["language"] is None  # auto-detect unless the workspace sets a hint
    assert "Delivery takes 2 to 3 days." in texts(meta)  # the agent replied to the transcript, like text


async def test_voice_usage_is_counted_against_the_monthly_quota(wsa, meta, monkeypatch):
    await set_plan(wsa, "pro")
    await _enable_ai(wsa)
    fake_llm(monkeypatch)
    stt(monkeypatch, duration=12.0)
    await audio_in(wsa, meta, "mediaVoice2", ogg_opus(12))
    async with await db_session() as db:
        tenant = await db.get(Tenant, wsa.tenant_id)
        assert voice.seconds_used_this_month(tenant) == 12.0


async def test_language_hint_is_passed_to_the_provider(wsa, meta, monkeypatch):
    await set_plan(wsa, "pro")
    await _enable_ai(wsa)
    fake_llm(monkeypatch)
    calls = stt(monkeypatch, text="kal delivery kab hogi", lang="hindi")
    async with await db_session() as db:
        tenant = await db.get(Tenant, wsa.tenant_id)
        tenant.settings = {**(tenant.settings or {}), "voice": {"language": "hi"}}
        await db.commit()
    await audio_in(wsa, meta, "mediaVoice3", ogg_opus(3))
    assert calls[0]["language"] == "hi"
    assert (await _last_in(wsa)).transcript_lang == "hi"


# ---- limits -----------------------------------------------------------------------------------------------------------------

async def test_a_note_longer_than_two_minutes_gets_a_polite_text_and_no_transcription(wsa, meta, monkeypatch):
    await set_plan(wsa, "pro")
    calls = stt(monkeypatch)
    await audio_in(wsa, meta, "mediaVoice4", ogg_opus(150))
    assert calls == []
    assert voice.TOO_LONG_TEXT in texts(meta)
    assert (await _last_in(wsa)).transcript is None


async def test_a_file_over_16_mb_gets_a_polite_text_and_no_transcription(wsa, meta, monkeypatch):
    await set_plan(wsa, "pro")
    calls = stt(monkeypatch)
    await audio_in(wsa, meta, "mediaVoice5", ogg_opus(10, size=voice.MAX_BYTES + 1))
    assert calls == []
    assert voice.TOO_BIG_TEXT in texts(meta)


async def test_a_provider_reported_duration_over_the_limit_is_refused_without_a_transcript(wsa, meta, monkeypatch):
    # Not Ogg, so the size is the only pre-check; the provider then reports the real duration.
    await set_plan(wsa, "pro")
    stt(monkeypatch, duration=180.0)
    await audio_in(wsa, meta, "mediaVoice6", b"not-ogg-bytes" * 10, mime="audio/mpeg")
    assert voice.TOO_LONG_TEXT in texts(meta)
    assert (await _last_in(wsa)).transcript is None


# ---- quota --------------------------------------------------------------------------------------------------------------------

async def test_over_quota_means_no_transcription_the_owner_is_told_and_the_customer_is_asked_to_type(wsa, meta, monkeypatch):
    await set_plan(wsa, "pro")
    await _enable_ai(wsa)
    fake_llm(monkeypatch)
    calls = stt(monkeypatch)
    events: list[tuple] = []

    async def record(tenant_id, event, data):
        events.append((event, data))

    monkeypatch.setattr(outbound_webhooks, "emit", record)
    async with await db_session() as db:
        tenant = await db.get(Tenant, wsa.tenant_id)
        tenant.settings = {**(tenant.settings or {}), "voice_usage": {voice._month_key(): 300 * 60.0}}
        await db.commit()
    await audio_in(wsa, meta, "mediaVoice7", ogg_opus(4))
    assert calls == []
    assert voice.OVER_QUOTA_TEXT in texts(meta)
    assert [e for e, _ in events].count("voice_quota_exceeded") == 1
    async with await db_session() as db:
        conv = await db.get(Conversation, (await _last_in(wsa)).conversation_id)
        assert "voice-limit" in (conv.labels or [])


async def test_quota_zero_refuses_even_when_the_duration_is_unknown(wsa, meta, monkeypatch):
    await set_plan(wsa, "pro")
    async with await db_session() as db:
        tenant = await db.get(Tenant, wsa.tenant_id)
        tenant.quotas_override = {"voice_minutes_per_month": 0}
        await db.commit()
    calls = stt(monkeypatch)
    await audio_in(wsa, meta, "mediaVoice8", b"not-ogg" * 20, mime="audio/mpeg")
    assert calls == []
    assert voice.OVER_QUOTA_TEXT in texts(meta)


# ---- keys: BYOK first, platform fallback --------------------------------------------------------------------------------

def _settings(**extra):
    base = dict(ai_model="claude-test", ai_gateway_api_key="", anthropic_api_key="", ai_gateway_model="gw",
                stt_platform_provider="openai", stt_platform_api_key="", stt_openai_model="whisper-1", stt_groq_model="whisper-large-v3-turbo")
    base.update(extra)
    return SimpleNamespace(**base)


def test_byok_openai_key_is_used_before_the_platform_key(monkeypatch):
    s = _settings(stt_platform_api_key="platform-stt-key")
    monkeypatch.setattr(voice, "get_settings", lambda: s)
    monkeypatch.setattr(ai_agent, "get_settings", lambda: s)
    tenant = Tenant(name="x", settings={"ai": {"enabled": True, "provider": "openai", "api_key_enc": encrypt("sk-own-openai-key")}})
    provider, key, own, model = voice.choose_stt(tenant)
    assert (provider, key, own, model) == ("openai", "sk-own-openai-key", True, "whisper-1")


def test_without_a_usable_own_key_the_platform_key_is_used(monkeypatch):
    s = _settings(stt_platform_api_key="platform-stt-key", stt_platform_provider="groq")
    monkeypatch.setattr(voice, "get_settings", lambda: s)
    monkeypatch.setattr(ai_agent, "get_settings", lambda: s)
    # The workspace's own key is for Anthropic, which has no speech-to-text: the platform STT key is used instead.
    tenant = Tenant(name="x", settings={"ai": {"enabled": True, "provider": "anthropic", "api_key_enc": encrypt("sk-ant-own")}})
    assert voice.choose_stt(tenant) == ("groq", "platform-stt-key", False, "whisper-large-v3-turbo")


def test_no_stt_key_at_all_is_a_clear_error(monkeypatch):
    s = _settings()
    monkeypatch.setattr(voice, "get_settings", lambda: s)
    monkeypatch.setattr(ai_agent, "get_settings", lambda: s)
    try:
        voice.choose_stt(Tenant(name="x", settings={}))
    except voice.SttError as exc:
        assert "No speech-to-text key" in str(exc)
    else:
        raise AssertionError("expected SttError")


# ---- gating and failures --------------------------------------------------------------------------------------------------

async def test_starter_and_growth_are_unchanged_no_download_no_transcript(wsa, meta, monkeypatch):
    await set_plan(wsa, "starter")
    calls = stt(monkeypatch)
    await audio_in(wsa, meta, "mediaVoice9", ogg_opus(5))
    assert calls == []
    assert [c for c in meta.calls if "mediaVoice9" in c["path"]] == []
    assert (await _last_in(wsa)).transcript is None


async def test_a_provider_failure_asks_the_customer_to_type(wsa, meta, monkeypatch):
    await set_plan(wsa, "pro")
    stt(monkeypatch, fail=True)
    await audio_in(wsa, meta, "mediaVoiceA", ogg_opus(5))
    assert voice.FAILED_TEXT in texts(meta)
    assert (await _last_in(wsa)).transcript is None


async def test_the_inbox_message_carries_the_transcript(wsa, meta, monkeypatch):
    await set_plan(wsa, "pro")
    stt(monkeypatch, text="Order status?", lang="english", duration=3.0)
    await audio_in(wsa, meta, "mediaVoiceB", ogg_opus(3))
    msg = await _last_in(wsa)
    items = (await wsa.get(f"/inbox/conversations/{msg.conversation_id}/messages")).json()
    items = items["items"] if isinstance(items, dict) else items
    row = next(m for m in items if m["id"] == str(msg.id))
    assert row["transcript"] == "Order status?" and row["transcript_lang"] == "en"


async def test_the_audio_is_not_stored_only_the_transcript_and_the_media_id(wsa, meta, monkeypatch):
    # The audio is held in memory only: the message row keeps the media id and the text, never the bytes.
    await set_plan(wsa, "pro")
    stt(monkeypatch)
    await audio_in(wsa, meta, "mediaVoiceC", ogg_opus(2))
    msg = await _last_in(wsa)
    assert msg.media_id == "mediaVoiceC"
    assert "OggS" not in repr(msg.payload)


# ---- Part A (3B.1 item 2): the in-app banner's status for voice minutes ------------------------------------------------------------

async def test_voice_status_reports_the_limit_for_pro_and_stays_quiet_under_it(wsa):
    await set_plan(wsa, "pro")
    body = (await wsa.get("/voice/status")).json()
    assert body["enabled"] is True and body["limit_minutes"] == 300 and body["over_limit"] is False


async def test_voice_status_is_over_limit_once_the_monthly_minutes_are_used(wsa):
    from sqlalchemy.orm.attributes import flag_modified
    from tests.test_phase3a import _tid
    await set_plan(wsa, "pro")
    async with await db_session() as db:
        from app.models.tenant import Tenant
        tenant = await db.get(Tenant, await _tid(wsa))
        tenant.settings = {**(tenant.settings or {}), "voice_usage": {voice._month_key(): 300 * 60}}
        flag_modified(tenant, "settings")
        await db.commit()
    body = (await wsa.get("/voice/status")).json()
    assert body["over_limit"] is True and body["used_minutes"] >= 300


async def test_voice_status_never_shows_the_banner_on_a_plan_without_voice_notes(wsa):
    await set_plan(wsa, "starter")
    body = (await wsa.get("/voice/status")).json()
    assert body["enabled"] is False and body["over_limit"] is False
