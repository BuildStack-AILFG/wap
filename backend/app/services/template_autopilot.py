"""Template autopilot (feature `template_autopilot`): AI drafts a WhatsApp template, checks it against house rules, and
after a Meta rejection writes a corrected version. Drafts are saved only; submitting goes through the tools layer.

Settings live in tenants.settings["template_autopilot"]:
  mode      "ask" (default: every resubmit waits for an approval) or "auto" (resubmits directly)
  attempts  {original template id: auto-fix attempts so far}, cap MAX_ATTEMPTS_PER_TEMPLATE
  day, today  the UTC day and how many fixes started that day, cap MAX_PER_TENANT_PER_DAY
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant import Tenant
from app.models.template import WhatsAppTemplate
from app.services import entitlements
from app.services.ai import agent as ai_agent
from app.services.whatsapp import templates as svc

log = logging.getLogger(__name__)

FEATURE = "template_autopilot"
MAX_ATTEMPTS_PER_TEMPLATE = 2
MAX_PER_TENANT_PER_DAY = 10
MAX_BODY = 1024
VAR_RE = re.compile(r"\{\{\s*(\d+)\s*\}\}")
SHORTENERS = ("bit.ly", "tinyurl", "t.co/", "goo.gl", "rb.gy", "cutt.ly", "is.gd", "ow.ly")
TRANSACTIONAL = re.compile(r"\b(order|delivery|shipped|receipt|appointment|booking|invoice|payment received|your account)\b", re.I)
PROMO = re.compile(r"\b(sale|offer|discount|% off|deal|festive|limited time|shop now|coupon|save up to)\b", re.I)
PROHIBITED = re.compile(r"\b(guaranteed returns|lottery|you have won|risk[- ]free|100% guaranteed)\b", re.I)
LANGUAGE_NOTE = {
    "en": "Write in English.",
    "hi": "Write in Hindi (Devanagari script).",
    "hinglish": "Write in Hinglish: Hindi words in Latin script, mixed with English, the way people chat on WhatsApp.",
}


class DraftError(Exception):
    pass


def settings_of(tenant: Tenant) -> dict:
    return dict((tenant.settings or {}).get("template_autopilot") or {})


def _save_settings(tenant: Tenant, ta: dict) -> None:
    tenant.settings = {**(tenant.settings or {}), "template_autopilot": ta}


def check_draft(*, category: str, body: str, body_examples: list[str], footer: str | None = None) -> list[str]:
    """House rules for a draft. Returns the list of rules it breaks (empty means it passes)."""
    problems: list[str] = []
    if category not in {"MARKETING", "UTILITY"}:
        problems.append("category must be MARKETING or UTILITY")
    text = (body or "").strip()
    if not text:
        problems.append("body is empty")
    if len(text) > MAX_BODY:
        problems.append(f"body is longer than {MAX_BODY} characters")
    variables = sorted({int(m) for m in VAR_RE.findall(text)})
    if variables:
        if VAR_RE.match(text) or re.search(r"\{\{\s*\d+\s*\}\}\s*$", text):
            problems.append("a variable is at the very start or end of the body")
        if re.search(r"\{\{\s*\d+\s*\}\}\s*\{\{\s*\d+\s*\}\}", text):
            problems.append("two variables are next to each other")
        samples = [s for s in (body_examples or []) if s and str(s).strip()]
        if len(samples) < len(variables):
            problems.append("every variable needs a realistic sample value")
    if any("\n" in str(s) for s in (body_examples or [])):
        problems.append("a sample value contains a newline")
    lowered = text.lower()
    if any(s in lowered for s in SHORTENERS):
        problems.append("URL shorteners are not allowed")
    if PROHIBITED.search(text):
        problems.append("contains misleading or prohibited wording")
    if category == "UTILITY" and PROMO.search(text):
        problems.append("reads like an offer, so it must be MARKETING, not UTILITY")
    if category == "MARKETING" and TRANSACTIONAL.search(text) and not PROMO.search(text):
        problems.append("a transactional message must be UTILITY, not MARKETING")
    if footer and len(footer) > 60:
        problems.append("footer is longer than 60 characters")
    return problems


def _prompt(category_hint: str | None, language: str, fix_note: str | None) -> str:
    parts = [
        "You write WhatsApp Business message templates that Meta will approve. Output ONLY JSON:",
        '{"name": snake_case_name, "category": "UTILITY" or "MARKETING", "body": text with {{1}}, {{2}} placeholders, '
        '"footer": short optional footer or "", "body_examples": [one realistic sample value per placeholder]}.',
        "Rules: UTILITY for transactional updates (orders, bookings, payments, reminders), MARKETING for offers and promotions. "
        "Never put a placeholder at the very start or end of the body, never put two placeholders next to each other, "
        "no URL shorteners, no newlines inside sample values, no misleading or prohibited claims. Body max 900 characters, no markdown.",
        LANGUAGE_NOTE.get(language, LANGUAGE_NOTE["en"]),
    ]
    if category_hint in {"MARKETING", "UTILITY"}:
        parts.append(f"Use category {category_hint}.")
    if fix_note:
        parts.append(fix_note)
    return " ".join(parts)


async def generate(db: AsyncSession, tenant: Tenant, goal: str, language: str, category_hint: str | None,
                   *, extra: str | None = None) -> dict:
    """AI draft that passes check_draft. Regenerates once with the broken rules named; raises DraftError if it still fails."""
    try:
        conn = ai_agent.connection(tenant)
        await ai_agent._meter(db, tenant, conn.own)
    except ai_agent.AIUnavailable as exc:
        raise DraftError(str(exc)) from exc
    note: str | None = None
    problems: list[str] = []
    for _ in range(2):  # the draft, then at most one correction
        raw = await ai_agent.complete(
            conn.key, max_tokens=700, model=conn.model, provider=conn.provider,
            system=_prompt(category_hint, language, note),
            messages=[{"role": "user", "content": goal + (f"\n\n{extra}" if extra else "")}],
        )
        data = ai_agent._parse_json(raw) or {}
        body = str(data.get("body") or "")
        examples = [str(x) for x in (data.get("body_examples") or [])]
        footer = str(data.get("footer") or "")[:60] or None
        category = str(data.get("category") or category_hint or "UTILITY").upper()
        if category_hint in {"MARKETING", "UTILITY"}:
            category = category_hint
        problems = check_draft(category=category, body=body, body_examples=examples, footer=footer)
        if not problems:
            return {"name": str(data.get("name") or "new_template")[:60], "category": category, "body": body,
                    "footer": footer, "body_examples": examples}
        note = "The previous answer broke these rules, fix them: " + "; ".join(problems) + "."
    raise DraftError("The AI draft broke a template rule: " + "; ".join(problems))


_NAME_CLEAN = re.compile(r"[^a-z0-9_]+")


async def unique_name(db: AsyncSession, tenant_id: uuid.UUID, language: str, wanted: str) -> str:
    base = _NAME_CLEAN.sub("_", wanted.lower()).strip("_")[:50] or "new_template"
    name, n = base, 1
    while (await db.execute(select(WhatsAppTemplate.id).where(WhatsAppTemplate.tenant_id == tenant_id, WhatsAppTemplate.name == name,
                                                               WhatsAppTemplate.language == language))).first():
        n += 1
        name = f"{base}_v{n}"
    return name


def fix_base_name(name: str) -> str:
    return re.sub(r"_v\d+$", "", name)


async def on_rejected(db: AsyncSession, tenant_id: uuid.UUID, template_id: uuid.UUID) -> str:
    """Called after Meta rejects a template. Returns what happened: skipped | attempt_cap | daily_cap | drafted | failed."""
    from app.services.tools import Actor, execute, record_blocked  # local import: tools import services

    tenant = await db.get(Tenant, tenant_id)
    if tenant is None or not await entitlements.has_feature(db, tenant, FEATURE):
        return "skipped"
    tpl = (await db.execute(select(WhatsAppTemplate).where(WhatsAppTemplate.id == template_id,
                                                            WhatsAppTemplate.tenant_id == tenant_id))).scalar_one_or_none()
    if tpl is None or tpl.status != "rejected":
        return "skipped"
    actor = Actor(type="ai", user_id=None, role="owner")
    ta = settings_of(tenant)
    today = datetime.now(timezone.utc).date().isoformat()
    if ta.get("day") != today:
        ta["day"], ta["today"] = today, 0
    attempts = dict(ta.get("attempts") or {})
    if attempts.get(str(tpl.id), 0) >= MAX_ATTEMPTS_PER_TEMPLATE:
        await record_blocked(db, tenant, actor, "draft_template", {"template_id": str(tpl.id)}, "attempt_cap",
                             "Stopped: two automatic fixes for this template were not enough. Edit it by hand.")
        return "attempt_cap"
    if ta.get("today", 0) >= MAX_PER_TENANT_PER_DAY:
        await record_blocked(db, tenant, actor, "draft_template", {"template_id": str(tpl.id)}, "daily_cap",
                             "Stopped: the daily limit for automatic template fixes was reached. It resets tomorrow.")
        return "daily_cap"
    # Count the attempt before running, so a crash cannot let it repeat without being counted.
    attempts[str(tpl.id)] = attempts.get(str(tpl.id), 0) + 1
    ta["attempts"], ta["today"] = attempts, ta.get("today", 0) + 1
    _save_settings(tenant, ta)
    await db.commit()
    await db.refresh(tenant)

    reason = tpl.meta_rejection_reason or "not stated"
    goal = (f"Rewrite this WhatsApp template so Meta approves it. Keep its purpose and its category ({tpl.category}). "
            f"Original body: {tpl.body}. Meta rejected it because: {reason}.")
    drafted = await execute(db, tenant, actor, "draft_template", {
        "goal": goal, "language": "en", "category_hint": tpl.category, "meta_language": tpl.language,
        "rewrite_of": str(tpl.id), "name": f"{fix_base_name(tpl.name)}_v{attempts[str(tpl.id)] + 1}",
    })
    if not drafted.ok:
        return "failed"
    mode = settings_of(tenant).get("mode", "ask")
    new_id = drafted.data["template_id"]
    submit_args = {"template_id": new_id}
    if mode == "auto":
        await execute(db, tenant, actor, "submit_template", submit_args)
    else:
        await execute(db, tenant, actor, "submit_template", submit_args, force_approval=True)
    return "drafted"
