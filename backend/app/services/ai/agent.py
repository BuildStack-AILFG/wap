"""AI agent: knowledge-grounded WhatsApp replies via Claude, OpenAI, Grok, Groq or Vercel AI Gateway, with human handoff and lead qualification."""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import get_settings
from app.core.crypto import CryptoError, decrypt
from app.models.contact import Contact
from app.models.conversation import Conversation, Message
from app.models.tenant import Tenant
from app.services import quotas
from app.services.ai import knowledge

log = logging.getLogger(__name__)

AGENT_TYPES = {"support", "leads", "sales"}
DEFAULT_HANDOFF_WORDS = ["human", "agent", "representative", "real person", "talk to someone", "speak to someone", "customer care"]
HISTORY_LIMIT = 12
# provider -> model used when the workspace doesn't pick one ("" = the ANTHROPIC default from settings). Ids checked against
# the AI Gateway catalogue (https://ai-gateway.vercel.sh/v1/models), xAI's model list and a live Groq /models call on 2026-10-05.
PROVIDERS = {"anthropic": "", "openai": "gpt-6-luna", "xai": "grok-4.7", "groq": "openai/gpt-oss-120b", "gateway": "anthropic/claude-sonnet-5.5"}


OPTION_RULES = (
    "- Almost every reply should end with ONE short question and give the customer tap buttons for it in \"options\": "
    "2-3 options (up to 6 only when they must pick from a longer list, e.g. products or services), each 1-3 words and at most 20 characters, "
    "plain words, no emoji, no letters or numbering, taken from the knowledge below (e.g. which product, plan, or next step like \"Book a demo\"). "
    "Do NOT write the options inside \"reply\" - they are shown as WhatsApp buttons under your message.\n"
    "- Leave \"options\" empty only when a button makes no sense (e.g. you asked for their name, email or a time).\n"
    "- If the customer's message is one of your earlier options (or a letter/number for it), they picked it: continue from it "
    "and don't ask the same question again.\n"
)
OPTIONS_MAX = 6
STYLE_RULES = (
    "- Sound like a friendly, real person from the team texting on WhatsApp, not a bot: simple everyday words, warm and direct.\n"
    "- Keep it SHORT: usually 1-3 short sentences (under 300 characters). Never more than 2 short paragraphs. One idea per message.\n"
    "- No bullet lists, headings, bold, markdown or long explanations unless the customer asks for details. Give the one fact they "
    "need, then move the chat forward.\n"
    "- Never say you are an AI, a bot or an assistant, and avoid robotic phrases like \"Great question\", \"I understand your concern\", "
    "\"As per\", \"Kindly\", \"I hope this helps\" or \"Feel free to\". Don't repeat the customer's question back.\n"
    "- At most one emoji, and only when it fits. Use the customer's first name now and then, not in every message.\n"
    "- If the customer writes in Hindi or Hinglish, reply the same way in simple words.\n"
)


LEAD_GUIDE = (
    "hot = ready to buy or book soon (asks price/availability/how to pay, gives a timeline or budget, wants a call or visit); "
    "warm = interested but still exploring or comparing; cold = not interested, just browsing, or no buying intent."
)


class AIUnavailable(Exception):
    """No usable API key / quota — automation should silently skip rather than error the webhook."""


@dataclass
class AIResult:
    reply: str
    handoff: bool = False
    confidence: float = 0.0
    collected: dict = field(default_factory=dict)
    options: list[str] = field(default_factory=list)  # tap buttons to show under the reply


def clean_options(raw) -> list[str]:
    """The model's suggested buttons: unique, non-empty, short enough for WhatsApp (20 chars for buttons, 24 for list rows)."""
    out: list[str] = []
    for o in raw if isinstance(raw, list) else []:
        t = re.sub(r"^\s*(?:[A-Da-d1-9][\).:-]\s*)", "", str(o or "")).strip().strip("*_\"'")
        if t and t.lower() not in {x.lower() for x in out}:
            out.append(t[:24].rstrip())
    return out[:OPTIONS_MAX]


def reply_message(reply: str, options: list[str]) -> dict:
    """send_message kwargs for an AI reply: reply buttons for 1-3 short options, a list for more, plain text otherwise."""
    from app.services.whatsapp import messaging  # local: messaging is heavier and not needed for prompt building
    if not options or len(reply) > 1024:
        return {"kind": "text", "text": reply}
    if len(options) <= 3 and all(len(o) <= 20 for o in options):
        inter = messaging.buttons_interactive(reply, [{"id": f"ai_opt_{i}", "title": o} for i, o in enumerate(options)])
    else:
        inter = messaging.list_interactive(reply, "Choose", [{"title": "Options", "rows": [{"id": f"ai_opt_{i}", "title": o} for i, o in enumerate(options)]}])
    return {"kind": "interactive", "interactive": inter, "text": reply}


def get_config(tenant: Tenant) -> dict:
    cfg = dict((tenant.settings or {}).get("ai") or {})
    return {
        "enabled": bool(cfg.get("enabled", False)),
        "agent_type": cfg.get("agent_type") if cfg.get("agent_type") in AGENT_TYPES else "support",
        "business_name": cfg.get("business_name") or tenant.name,
        "persona_name": cfg.get("persona_name") or "Assistant",
        "tone": cfg.get("tone") or "friendly and professional",
        "language": cfg.get("language") or "match the customer's language",
        "instructions": cfg.get("instructions") or "",
        "handoff_keywords": cfg.get("handoff_keywords") or DEFAULT_HANDOFF_WORDS,
        "handoff_message": cfg.get("handoff_message") or "Sure — I'm connecting you with a member of our team. They'll reply here shortly.",
        "fallback_message": cfg.get("fallback_message") or "",
        "qualification_fields": cfg.get("qualification_fields") or [],
        "min_confidence": float(cfg.get("min_confidence", 0.35)),
        "option_replies": cfg.get("option_replies", True) is not False,
        "reply_delay_seconds": max(0, min(int(cfg.get("reply_delay_seconds", 8) or 0), 20)),
        "provider": cfg.get("provider") if cfg.get("provider") in PROVIDERS else "anthropic",
        "model": cfg.get("model") or "",
        "has_own_key": bool(cfg.get("api_key_enc")),
    }


@dataclass
class AIConn:
    provider: str
    key: str
    own: bool  # the workspace's own key (unmetered) vs the platform's (counts against the plan's included replies)
    model: str


def connection(tenant: Tenant) -> AIConn:
    """Which provider, key and model to call. The workspace's own key wins; the platform key is the metered fallback."""
    cfg, s = get_config(tenant), get_settings()
    enc = ((tenant.settings or {}).get("ai") or {}).get("api_key_enc")
    if enc:
        try:
            key = decrypt(enc)
        except CryptoError as exc:
            raise AIUnavailable("Stored AI key could not be decrypted.") from exc
        return AIConn(cfg["provider"], key, True, cfg["model"] or PROVIDERS[cfg["provider"]] or s.ai_model)
    if s.ai_gateway_api_key:
        return AIConn("gateway", s.ai_gateway_api_key, False, (cfg["provider"] == "gateway" and cfg["model"]) or s.ai_gateway_model)
    if s.anthropic_api_key:
        return AIConn("anthropic", s.anthropic_api_key, False, (cfg["provider"] == "anthropic" and cfg["model"]) or s.ai_model)
    raise AIUnavailable("No AI key configured for this workspace.")


def _api_key(tenant: Tenant) -> tuple[str, bool]:
    conn = connection(tenant)
    return conn.key, conn.own


def _month_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def usage_this_month(tenant: Tenant) -> int:
    return int(((tenant.settings or {}).get("ai_usage") or {}).get(_month_key(), 0))


async def _meter(db: AsyncSession, tenant: Tenant, own_key: bool) -> None:
    """Enforce the plan's included AI replies when the platform's key is used; always count usage."""
    used = usage_this_month(tenant)
    if not own_key:
        limit = (await quotas.quotas_for(db, tenant.id)).get("ai_replies_included_per_month")
        if limit is not None and 0 <= limit <= used:
            raise AIUnavailable("Included AI replies for this month are used up.")
    usage = {_month_key(): used + 1}  # keep only the current month
    tenant.settings = {**(tenant.settings or {}), "ai_usage": usage}
    flag_modified(tenant, "settings")


async def complete(api_key: str, *, system: str, messages: list[dict], model: str | None = None, max_tokens: int = 700, provider: str = "anthropic") -> str:
    """One model call. Claude and AI Gateway speak the Anthropic Messages API (the gateway translates it for every provider's
    models); OpenAI and xAI are called through their Responses API, Groq through its OpenAI-compatible Chat Completions."""
    settings = get_settings()
    if provider == "groq":
        url = f"{settings.groq_api_base.rstrip('/')}/v1/chat/completions"
        payload = {"model": model or PROVIDERS["groq"], "messages": [{"role": "system", "content": system}, *messages], "max_tokens": max(max_tokens * 4, 2000)}
        headers = {"Authorization": f"Bearer {api_key}", "content-type": "application/json"}
    elif provider in ("openai", "xai"):
        base = settings.openai_api_base if provider == "openai" else settings.xai_api_base
        # reasoning models spend output tokens thinking before they answer, so leave headroom for the visible reply
        url = f"{base.rstrip('/')}/v1/responses"
        payload = {"model": model or PROVIDERS[provider], "instructions": system, "input": messages, "max_output_tokens": max(max_tokens * 4, 2000)}
        headers = {"Authorization": f"Bearer {api_key}", "content-type": "application/json"}
    else:
        base = settings.ai_gateway_api_base if provider == "gateway" else settings.anthropic_api_base
        url = f"{base.rstrip('/')}/v1/messages"
        payload = {"model": model or (settings.ai_gateway_model if provider == "gateway" else settings.ai_model), "max_tokens": max_tokens, "system": system, "messages": messages}
        headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0)) as http:
            resp = await http.post(url, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise AIUnavailable(f"AI provider unreachable: {exc.__class__.__name__}") from exc
    if resp.status_code >= 400:
        try:
            err = resp.json().get("error")
            msg = err.get("message", "") if isinstance(err, dict) else str(err or "")
        except Exception:  # noqa: BLE001
            msg = ""
        raise AIUnavailable(f"AI provider error {resp.status_code}: {msg[:200]}")
    data = resp.json()
    if provider == "groq":
        return str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
    if provider in ("openai", "xai"):
        if isinstance(data.get("output_text"), str):
            return data["output_text"].strip()
        return "".join(c.get("text", "") for item in data.get("output", []) if item.get("type") == "message"
                       for c in item.get("content", []) if c.get("type") in ("output_text", "text")).strip()
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()


def _parse_json(raw: str) -> dict | None:
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


async def _history(db: AsyncSession, conv: Conversation) -> list[dict]:
    rows = (await db.execute(
        select(Message).where(Message.conversation_id == conv.id, Message.is_internal.is_(False), Message.body.is_not(None))
        .order_by(Message.created_at.desc()).limit(HISTORY_LIMIT)
    )).scalars().all()
    turns: list[dict] = []
    for m in reversed(rows):
        role = "user" if m.direction == "in" else "assistant"
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"] += f"\n{m.body}"
        else:
            turns.append({"role": role, "content": m.body or ""})
    while turns and turns[0]["role"] != "user":
        turns.pop(0)
    return turns


def wants_human(text: str, keywords: list[str]) -> bool:
    lowered = f" {text.lower()} "
    return any(f" {k.lower().strip()} " in lowered or (len(k) > 5 and k.lower() in lowered) for k in keywords if k.strip())


def _known(contact: Contact) -> str:
    """What the business already knows about this customer (answers saved by flows, lead forms, the AI itself), so the agent
    can pick up where a flow left off instead of asking again."""
    known = {k: v for k, v in (contact.custom_fields or {}).items() if not str(k).startswith("_") and v not in (None, "")}
    tags = [t for t in (contact.tags or []) if t]
    lines = ([f"Known about this customer: {json.dumps(dict(list(known.items())[:20]), ensure_ascii=False)[:1200]}"] if known else []) + \
        ([f"Customer tags: {', '.join(tags[:15])}"] if tags else [])
    return "\n".join(lines) + ("\n" if lines else "")


def build_system_prompt(cfg: dict, contact: Contact, chunks: list[str], extra: str = "") -> str:
    role = {
        "support": "You answer customer questions accurately using the business knowledge below.",
        "leads": "You qualify inbound leads: be helpful, then naturally collect the missing qualification details, one question at a time.",
        "sales": "You help customers choose and buy: recommend from the knowledge below and guide them to a decision.",
    }[cfg["agent_type"]]
    kb = "\n\n".join(f"[{i + 1}] {c}" for i, c in enumerate(chunks)) or "(no relevant knowledge found)"
    fields = ""
    if cfg["agent_type"] == "leads" and cfg["qualification_fields"]:
        known = contact.custom_fields or {}
        missing = [f for f in cfg["qualification_fields"] if not known.get(f)]
        fields = (f"\nQualification fields to collect: {', '.join(cfg['qualification_fields'])}."
                  f"\nAlready known: {json.dumps({k: known[k] for k in cfg['qualification_fields'] if known.get(k)})}."
                  f"\nStill missing: {', '.join(missing) or 'none — thank them and say the team will follow up'}.")
    return (
        f"You are {cfg['persona_name']}, the WhatsApp assistant for {cfg['business_name']}. {role}\n"
        f"Tone: {cfg['tone']}. Language: {cfg['language']}.\n"
        "Rules:\n"
        "- Ground every factual claim in the knowledge below or the conversation. Never invent prices, policies, or availability.\n"
        "- If the knowledge doesn't cover the question, say you'll get a teammate to help and set handoff=true.\n"
        "- If the customer is upset, asks for a human, or needs an action you can't do (refunds, account changes), set handoff=true.\n"
        f"{STYLE_RULES}"
        f"{OPTION_RULES if cfg['option_replies'] else ''}"
        f"{('- Business instructions: ' + cfg['instructions']) if cfg['instructions'] else ''}{fields}{extra}\n\n"
        f"Customer name: {contact.name}\n{_known(contact)}\nKNOWLEDGE:\n{kb}\n\n"
        f"Also rate the lead from the whole conversation: {LEAD_GUIDE}\n"
        'Respond with ONLY a JSON object: {"reply": string, "options": array of short button labels (empty array if none), '
        '"handoff": boolean, "confidence": number between 0 and 1, '
        '"collected": object of qualification field -> value the customer just gave (empty object if none), '
        '"lead_score": "hot" | "warm" | "cold", "score_reason": one short sentence}.'
    )


async def answer(db: AsyncSession, tenant: Tenant, conv: Conversation, contact: Contact, question: str, *, extra_instructions: str = "") -> AIResult:
    cfg = get_config(tenant)
    if wants_human(question, cfg["handoff_keywords"]):
        return AIResult(reply=cfg["handoff_message"], handoff=True, confidence=1.0)

    conn = connection(tenant)
    await _meter(db, tenant, conn.own)
    chunks = await knowledge.retrieve(db, tenant.id, question)
    history = await _history(db, conv)
    if not history or history[-1]["role"] != "user":
        history.append({"role": "user", "content": question})

    raw = await complete(conn.key, system=build_system_prompt(cfg, contact, chunks, extra_instructions), messages=history, model=conn.model, provider=conn.provider)
    data = _parse_json(raw)
    if data is None:  # model ignored the format — treat the raw text as the reply, low confidence
        return AIResult(reply=raw[:1500], confidence=0.5)

    result = AIResult(
        reply=str(data.get("reply", "")).strip()[:3000], handoff=bool(data.get("handoff", False)),
        confidence=max(0.0, min(1.0, float(data.get("confidence", 0.6) or 0))), collected=data.get("collected") if isinstance(data.get("collected"), dict) else {},
        options=clean_options(data.get("options")) if cfg["option_replies"] else [],
    )
    from app.services import lead_scoring  # local import: lead_scoring imports this module
    await lead_scoring.apply(db, tenant, contact, data.get("lead_score"), data.get("score_reason"))
    if cfg["agent_type"] == "leads" and result.collected and cfg["qualification_fields"]:
        contact.custom_fields = {**(contact.custom_fields or {}), **{k: str(v) for k, v in result.collected.items() if k in cfg["qualification_fields"] and v}}
    if not result.handoff and result.confidence < cfg["min_confidence"]:
        result.handoff, result.options = True, []
        result.reply = cfg["fallback_message"] or cfg["handoff_message"]
    if not result.reply:
        result.handoff, result.reply, result.options = True, cfg["handoff_message"], []
    return result


async def match_intent(db: AsyncSession, tenant: Tenant, text: str, candidates: list[tuple[uuid.UUID, str]]) -> uuid.UUID | None:
    """AI Intent Match: which saved reply (if any) does this message mean? Returns candidate id or None."""
    if not candidates:
        return None
    conn = connection(tenant)
    await _meter(db, tenant, conn.own)
    listing = "\n".join(f"{i}: {trigger}" for i, (_, trigger) in enumerate(candidates))
    raw = await complete(
        conn.key, max_tokens=50, model=conn.model, provider=conn.provider,
        system=("You route WhatsApp messages. Given a customer message and a numbered list of intents, reply with ONLY the number of the intent the message clearly "
                "means, or -1 if none match. No other text.\n\nIntents:\n" + listing),
        messages=[{"role": "user", "content": text[:1000]}],
    )
    m = re.search(r"-?\d+", raw)
    if not m:
        return None
    idx = int(m.group(0))
    return candidates[idx][0] if 0 <= idx < len(candidates) else None


async def meter_call(db: AsyncSession, tenant: Tenant, own_key: bool) -> None:
    """Phase 3B: count one model call made outside a reply (the AI coach). Platform-key calls count against the included replies."""
    await _meter(db, tenant, own_key)
