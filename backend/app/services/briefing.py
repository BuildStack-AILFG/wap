"""Owner daily briefing (Pro/Premium feature `owner_briefing`).

Once a day, at the workspace's chosen hour, the owner gets yesterday's numbers on WhatsApp. Rules this module keeps:

- WhatsApp is the only channel. Nothing in this module sends email.
- The message is sent from the PLATFORM's WhatsApp number (env PLATFORM_WA_*), never from the workspace's own number.
- It is one approved utility template (PLATFORM_BRIEFING_TEMPLATE_NAME), with variables only, no free text.
- The owner must opt in first (their number and the time of opt-in are stored). Nothing is sent before that.
- If the platform sender, the template approval, or the send itself fails, nothing else is tried. The failure is recorded and the
  dashboard shows "Daily briefing could not be sent: <reason>".
- Idempotent per workspace per local day: after one success nothing else goes out that day. A failed first attempt gets exactly one
  retry, on the next scheduler pass the same day. Then it stops.
- Replying STOP from the owner's number switches the briefing off (see handle_owner_reply).

State lives in tenants.settings["owner_briefing"], so no migration is needed.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import get_settings
from app.models.tenant import Tenant
from app.services import entitlements, roi, team_hub
from app.services.phone import InvalidPhone, normalize_phone
from app.services.whatsapp.graph import GraphClient, GraphError

log = logging.getLogger(__name__)

KEY = "owner_briefing"
FEATURE = "owner_briefing"
DEFAULT_SEND_HOUR = 8
MAX_ATTEMPTS_PER_DAY = 2  # the first send plus one same-day retry
STOP_WORDS = {"STOP", "UNSUBSCRIBE", "BAND KARO", "BANDKARO"}
BRIEFING_RETRY_AFTER_MINUTES = 30  # the one same-day retry waits at least this long after the failed attempt
NAMES_SHOWN = 3
# The approved body. Variables {{3}}-{{6}} carry values only (the labels live in this text); each value is one line.
TEMPLATE_BODY = (
    "Good morning {{1}}, here is your TalkForGrow summary for {{2}}.\n\n"
    "Chats and leads: {{3}}\nReplies: {{4}}\nCampaigns: {{5}}\nPayments: {{6}}\n"
    "Waiting for your reply: {{7}}\n\nOpen your dashboard for the full report."
)


class BriefingError(Exception):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.message, self.status = message, status


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _cfg(tenant: Tenant) -> dict:
    return dict((tenant.settings or {}).get(KEY) or {})


def _opted_in(cfg: dict) -> bool:
    return bool(cfg.get("owner_phone") and cfg.get("opt_in_at") and cfg.get("opt_in_phone") == cfg.get("owner_phone") and not cfg.get("opted_out_at"))


def config_view(tenant: Tenant) -> dict:
    cfg = _cfg(tenant)
    return {
        "enabled": bool(cfg.get("enabled")),
        "send_hour": int(cfg.get("send_hour", DEFAULT_SEND_HOUR)),
        "owner_phone": cfg.get("owner_phone"),
        "owner_name": cfg.get("owner_name"),
        "opted_in": _opted_in(cfg),
        "opted_in_at": cfg.get("opt_in_at"),
        "opted_out_at": cfg.get("opted_out_at"),
        "timezone": str(team_hub.tenant_tz(tenant)),
        "last": {"date": cfg.get("date"), "status": cfg.get("status"), "reason": cfg.get("reason"), "attempts": int(cfg.get("attempts") or 0),
                 "sent_at": cfg.get("sent_at"), "attempted_at": cfg.get("last_attempt_at")},
        "platform_ready": platform_problem() is None,
        "platform_problem": platform_problem(),
    }


async def save_settings(db: AsyncSession, tenant: Tenant, *, enabled: bool, send_hour: int, owner_phone: str | None,
                        owner_name: str | None, owner_opt_in: bool, now: datetime | None = None) -> dict:
    now = now or utcnow()
    if not 0 <= send_hour <= 23:
        raise BriefingError("Choose an hour between 0 and 23.")
    cfg = _cfg(tenant)
    phone = None
    if owner_phone and owner_phone.strip():
        try:
            phone = normalize_phone(owner_phone, str((tenant.settings or {}).get("default_country_code") or "91"))
        except InvalidPhone as exc:
            raise BriefingError(str(exc))
    new = {**cfg, "enabled": bool(enabled), "send_hour": send_hour, "owner_phone": phone,
           "owner_name": (owner_name or "").strip()[:60] or None}
    if phone is None or not owner_opt_in:
        new.update(opt_in_at=None, opt_in_phone=None)  # withdrawing consent (or no number) clears the opt-in
    elif cfg.get("opt_in_phone") != phone or cfg.get("opted_out_at"):
        new.update(opt_in_at=now.isoformat(), opt_in_phone=phone, opted_out_at=None)  # a fresh opt-in
    if new["enabled"] and not _opted_in(new):
        raise BriefingError("Tick the owner opt-in box to turn the daily briefing on.")
    tenant.settings = {**(tenant.settings or {}), KEY: new}
    flag_modified(tenant, "settings")
    await db.commit()
    return config_view(tenant)


def platform_problem() -> str | None:
    """Why the platform sender can't send the briefing right now, or None when it can."""
    s = get_settings()
    if not s.platform_wa_phone_number_id or not s.platform_wa_access_token:
        return "The platform WhatsApp sender isn't set up yet."
    if not s.platform_briefing_template_approved:
        return "The briefing template isn't approved by Meta yet."
    return None


def is_stop_text(text: str | None) -> bool:
    """True for STOP and its variants (case, punctuation and extra spaces ignored): stop, unsubscribe, band karo."""
    cleaned = re.sub(r"[^A-Za-z ]", " ", text or "").upper()
    return " ".join(cleaned.split()) in STOP_WORDS


def _inr(paise: int) -> str:
    return f"₹{paise / 100:,.0f}"


def template_values(owner_name: str | None, day: date, summary: dict, waiting: list[str]) -> list[str]:
    """Values for the seven body variables, in order. Meta rejects newlines inside a variable, so everything is one line."""
    first = (owner_name or "there").split()[0] if (owner_name or "").strip() else "there"
    names = ", ".join(n.replace("\n", " ").strip() for n in waiting[:NAMES_SHOWN]) if waiting else "no one"
    rev = summary["revenue"]
    return [
        first,
        f"{day.day} {day.strftime('%b %Y')}",
        f"{summary['conversations']} chats, {summary['leads']} new leads, {summary['hot_leads']} hot",
        f"AI {summary['ai_impact']['ai_replies']}, team {summary['ai_impact']['team_replies']}",
        f"{summary['broadcasts']['sent']} sent, {summary['broadcasts']['delivered']} delivered, {summary['broadcasts']['read']} read",
        f"{rev['links_created']} links sent, {rev['links_paid']} paid, {_inr(rev['collected'])} collected",
        names,
    ]


async def _deliver(to: str, values: list[str]) -> str:
    """Sends the template from the platform number. Raises GraphError on a Meta refusal."""
    s = get_settings()
    components = [{"type": "body", "parameters": [{"type": "text", "text": v} for v in values]}]
    return await GraphClient(s.platform_wa_access_token).send_template(
        s.platform_wa_phone_number_id, to, s.platform_briefing_template_name, s.platform_briefing_template_language, components)


def _parse_time(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def _reason(exc: Exception) -> str:
    if isinstance(exc, GraphError):
        if exc.is_auth_error:
            return "The platform WhatsApp access token was rejected."
        return f"WhatsApp refused the message: {exc.message}"[:200]
    return "Couldn't reach WhatsApp."


async def run_for_tenant(db: AsyncSession, tenant: Tenant, *, now: datetime | None = None) -> str:
    """One scheduler pass for one workspace. Returns: disabled | no_feature | not_opted_in | waiting | already_sent | gave_up | sent | failed."""
    now = now or utcnow()
    cfg = _cfg(tenant)
    if not cfg.get("enabled"):
        return "disabled"
    if not await entitlements.has_feature(db, tenant, FEATURE):
        return "no_feature"
    if not _opted_in(cfg):
        return "not_opted_in"
    tz = team_hub.tenant_tz(tenant)
    local = now.astimezone(tz)
    today = local.date().isoformat()
    if local.hour < int(cfg.get("send_hour", DEFAULT_SEND_HOUR)):
        return "waiting"
    same_day = cfg if cfg.get("date") == today else {}
    if same_day.get("status") == "sent":
        return "already_sent"
    attempts = int(same_day.get("attempts") or 0)
    if attempts >= MAX_ATTEMPTS_PER_DAY:
        return "gave_up"
    if attempts > 0:  # the one retry: not before the gap has passed since the failed attempt
        last = _parse_time(same_day.get("last_attempt_at"))
        if last is not None and now - last < timedelta(minutes=BRIEFING_RETRY_AFTER_MINUTES):
            return "retry_wait"

    # Record the attempt before calling Meta, so a crash between the send and the save can never cause a second send.
    attempts += 1
    tenant.settings = {**(tenant.settings or {}), KEY: {**cfg, "date": today, "attempts": attempts, "status": "pending", "reason": None,
                                                        "last_attempt_at": now.isoformat()}}
    flag_modified(tenant, "settings")
    await db.commit()

    report_day = local.date() - timedelta(days=1)
    status, reason = "sent", None
    problem = platform_problem()
    if problem:
        status, reason = "failed", problem
    else:
        summary = await roi.summary(db, tenant, report_day, report_day)
        waiting = [c.name for c in await roi.waiting_contacts(db, tenant.id, now)]
        values = template_values(cfg.get("owner_name"), report_day, summary, waiting)
        try:
            await _deliver(cfg["owner_phone"], values)
        except Exception as exc:  # noqa: BLE001 — any failure is recorded, never retried through another channel
            log.warning("owner briefing failed for tenant %s: %s", tenant.id, exc)
            status, reason = "failed", _reason(exc)

    current = _cfg(tenant)
    tenant.settings = {**(tenant.settings or {}), KEY: {**current, "date": today, "attempts": attempts, "status": status, "reason": reason,
                                                        "last_attempt_at": now.isoformat(),
                                                        "sent_at": now.isoformat() if status == "sent" else current.get("sent_at")}}
    flag_modified(tenant, "settings")
    await db.commit()
    return status


async def send_due(session_factory, *, now: datetime | None = None) -> int:
    """Called from the scheduler tick. Returns how many briefings were sent in this pass."""
    now = now or utcnow()
    async with session_factory() as db:
        ids = (await db.execute(select(Tenant.id).where(Tenant.settings[KEY]["enabled"].as_boolean().is_(True)))).scalars().all()
    sent = 0
    for tid in ids:
        async with session_factory() as db:
            try:
                tenant = await db.get(Tenant, tid)
                if tenant is not None and await run_for_tenant(db, tenant, now=now) == "sent":
                    sent += 1
            except Exception:  # noqa: BLE001 — one workspace must not stop the others
                log.exception("owner briefing pass failed for tenant %s", tid)
                await db.rollback()
    return sent


async def handle_owner_reply(db: AsyncSession, from_phone: str, text: str) -> int:
    """An owner replied STOP from their number: switch their briefing off and remember the opt-out. Returns workspaces affected.
    Turning it back on needs a fresh opt-in. Wiring this to the platform number's inbound webhook is a separate setup step."""
    if not is_stop_text(text):
        return 0
    digits = "".join(ch for ch in (from_phone or "") if ch.isdigit())
    if not digits:
        return 0
    tenants = (await db.execute(select(Tenant).where(Tenant.settings[KEY]["owner_phone"].as_string() == digits))).scalars().all()
    for tenant in tenants:
        cfg = _cfg(tenant)
        tenant.settings = {**(tenant.settings or {}), KEY: {**cfg, "enabled": False, "opt_in_at": None, "opt_in_phone": None, "opted_out_at": utcnow().isoformat()}}
        flag_modified(tenant, "settings")
    await db.commit()
    return len(tenants)


async def handle_platform_messages(db: AsyncSession, value: dict) -> int:
    """Inbound messages on TalkForGrow's own number. The only thing acted on is STOP from an owner. Nothing is stored for any
    workspace: no contact, conversation or message rows are created here. Returns the number of workspaces switched off."""
    switched = 0
    for m in value.get("messages", []) or []:
        text = ((m.get("text") or {}).get("body") or (m.get("button") or {}).get("text") or "")
        switched += await handle_owner_reply(db, str(m.get("from") or ""), text)
    return switched


def platform_number_id() -> str:
    return get_settings().platform_wa_phone_number_id or ""


def notice(tenant: Tenant, today: date) -> dict | None:
    """The in-app notice when the last briefing could not be sent (shown for today and yesterday)."""
    cfg = _cfg(tenant)
    if not cfg.get("enabled") or cfg.get("status") != "failed" or not cfg.get("date"):
        return None
    if cfg["date"] < (today - timedelta(days=1)).isoformat():
        return None
    return {"id": f"briefing-{cfg['date']}", "type": "error", "title": "Daily briefing could not be sent",
            "detail": (cfg.get("reason") or "Unknown reason")[:160], "href": "/dashboard/settings?tab=briefing",
            "at": cfg.get("last_attempt_at") or utcnow().isoformat()}
