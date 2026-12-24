"""
Background jobs, run in-process (lib/PHASES.md: no Celery/Redis until a trigger fires). One instance is elected leader with a
Postgres advisory lock, so running two API replicas never double-sends a broadcast or double-resumes a flow.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, exists, select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.config import get_settings
from app.db import session as db_session
from app.models.conversation import Conversation, Message
from app.models.tenant import Tenant
from app.models.webhook import WebhookIngress
from app.models.whatsapp_account import WhatsAppAccount
from app.services import billing, broadcasts, briefing, followups, lead_sources, payment_links, team_hub
from app.services.onboarding import generate as onboarding_generate
from app.services.revenue_autopilot import engine as revenue_autopilot
from app.services import ai_coach
from app.services.automation import dispatcher, flow_engine
from app.services.whatsapp import accounts as wa_accounts
from app.services.whatsapp import messaging
from app.services.whatsapp.graph import GraphError
from app.services.whatsapp.templates import sync_templates

log = logging.getLogger(__name__)

LOCK_KEY = 7_262_026_001
ACCOUNT_REFRESH_EVERY = timedelta(minutes=60)
INGRESS_RETENTION = timedelta(days=30)

_task: asyncio.Task | None = None
_stop = asyncio.Event()
_last_cleanup: datetime | None = None
_last_billing: datetime | None = None
BILLING_EVERY = timedelta(minutes=30)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def _job(name: str, fn, *args) -> int:
    """Run one scheduler job on its own. A failure is logged and counted as zero, so the jobs after it still run."""
    try:
        return await fn(*args)
    except Exception:  # noqa: BLE001
        log.exception("scheduler job %s failed", name)
        return 0


async def tick() -> dict[str, int]:
    """One pass over every job. Exposed separately so tests (and an admin endpoint) can run it deterministically."""
    stats = {"broadcasts": 0, "flows": 0, "followups": 0, "lead_sources": 0, "delayed_replies": 0, "accounts": 0, "payment_links": 0, "team_summaries": 0, "owner_briefings": 0}

    async with db_session.async_session_factory() as db:
        for bid in await broadcasts.due_broadcasts(db):
            broadcasts.start_in_background(bid)
            stats["broadcasts"] += 1

    async with db_session.async_session_factory() as db:
        due = await flow_engine.due_executions(db)
        for ex in due:
            try:
                await flow_engine.resume_timed(db, ex)
                stats["flows"] += 1
            except Exception:  # noqa: BLE001
                log.exception("resuming execution %s failed", ex.id)
                await db.rollback()

    stats["lead_sources"] = await _job("lead_sources", lead_sources.poll_all, db_session.async_session_factory)
    stats["followups"] = await _job("followups", followups.run_due, db_session.async_session_factory)
    stats["delayed_replies"] = await _job("delayed_replies", _send_delayed_replies)
    stats["accounts"] = await _job("accounts", _refresh_accounts)
    stats["payment_links"] = await _job("payment_links", payment_links.poll_open_links)
    stats["team_summaries"] = await _job("team_summaries", team_hub.send_daily_summaries, db_session.async_session_factory)
    stats["owner_briefings"] = await _job("owner_briefings", briefing.send_due, db_session.async_session_factory)
    stats["onboarding_steps"] = await _job("onboarding", onboarding_generate.run_due, db_session.async_session_factory)
    stats["ai_coach"] = await _job("ai_coach", ai_coach.run_due, db_session.async_session_factory)
    stats["revenue_autopilot"] = await _job("revenue_autopilot", revenue_autopilot.run_due, db_session.async_session_factory)
    await _job("billing_housekeeping", _billing_housekeeping)
    await _job("cleanup", _cleanup)
    return stats


async def _send_delayed_replies() -> int:
    """'Delayed reply': nobody answered within N minutes -> send the workspace's holding message once per inbound burst."""
    sent = 0
    async with db_session.async_session_factory() as db:
        tenants = (await db.execute(select(Tenant).where(Tenant.settings["auto_replies"]["delayed"]["enabled"].as_boolean().is_(True)))).scalars().all()
        for tenant in tenants:
            cfg = tenant.settings["auto_replies"]["delayed"]
            message = (cfg.get("message") or "").strip()
            if not message:
                continue
            minutes = max(1, min(int(cfg.get("minutes") or 5), 1440))
            now = utcnow()
            answered = exists().where(Message.conversation_id == Conversation.id, Message.direction == "out", Message.created_at >= Conversation.last_inbound_at)
            convs = (await db.execute(select(Conversation).where(
                Conversation.tenant_id == tenant.id, Conversation.status == "open", Conversation.inbox_status == "bot", Conversation.unread_count > 0,
                Conversation.last_inbound_at <= now - timedelta(minutes=minutes), Conversation.last_inbound_at > now - messaging.WINDOW, ~answered,
            ).limit(50))).scalars().all()
            for conv in convs:
                account = await db.get(WhatsAppAccount, conv.account_id)
                contact = await db.get(dispatcher.Contact, conv.contact_id)
                if account and contact and account.status == "connected":
                    await dispatcher._bot_text(db, account, conv, contact, message, "delayed")
                    sent += 1
    return sent


async def _refresh_accounts() -> int:
    """Hourly: refresh number quality and pull template statuses (backstop for missed webhooks)."""
    done = 0
    async with db_session.async_session_factory() as db:
        stale = (await db.execute(select(WhatsAppAccount).where(
            WhatsAppAccount.status == "connected", (WhatsAppAccount.last_synced_at.is_(None)) | (WhatsAppAccount.last_synced_at < utcnow() - ACCOUNT_REFRESH_EVERY)
        ).limit(5))).scalars().all()
        for account in stale:
            try:
                await wa_accounts.refresh_account(db, account)
                await sync_templates(db, account)
                done += 1
            except GraphError as exc:
                log.warning("periodic refresh failed for account %s: %s", account.id, exc)
                account.last_synced_at = utcnow()  # back off instead of retrying every tick
                await db.commit()
    return done


async def _billing_housekeeping() -> None:
    """Every 30 minutes: end lapsed trials/plans and send renewal reminders."""
    global _last_billing
    if _last_billing and utcnow() - _last_billing < BILLING_EVERY:
        return
    _last_billing = utcnow()
    try:
        await billing.housekeeping()
    except Exception:  # noqa: BLE001
        log.exception("billing housekeeping failed")


async def _cleanup() -> None:
    global _last_cleanup
    if _last_cleanup and utcnow() - _last_cleanup < timedelta(hours=6):
        return
    _last_cleanup = utcnow()
    async with db_session.async_session_factory() as db:
        await db.execute(delete(WebhookIngress).where(WebhookIngress.created_at < utcnow() - INGRESS_RETENTION))
        await db.commit()


async def _acquire_leader(conn: AsyncConnection) -> bool:
    return bool((await conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY})).scalar())


async def _loop() -> None:
    interval = get_settings().scheduler_interval_seconds
    conn: AsyncConnection | None = None
    leader = False
    while not _stop.is_set():
        try:
            if conn is None or conn.closed:
                conn = await db_session.engine.connect()
                leader = False
            if not leader:
                leader = await _acquire_leader(conn)
                if leader:
                    log.info("scheduler: this instance is the leader")
            else:
                await conn.execute(text("SELECT 1"))  # detect a dropped connection (which would silently release the lock)
            if leader:
                await tick()
        except Exception:  # noqa: BLE001 — the loop must survive anything
            log.exception("scheduler tick failed")
            leader = False
            if conn is not None:
                try:
                    await conn.close()
                except Exception:  # noqa: BLE001
                    pass
                conn = None
        try:
            await asyncio.wait_for(_stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass
    if conn is not None:
        await conn.close()


def start() -> None:
    global _task
    if not get_settings().scheduler_enabled or _task is not None:
        return
    _stop.clear()
    _task = asyncio.create_task(_loop(), name="scheduler")


async def stop() -> None:
    global _task
    _stop.set()
    if _task is not None:
        await _task
        _task = None
    await broadcasts.drain()
