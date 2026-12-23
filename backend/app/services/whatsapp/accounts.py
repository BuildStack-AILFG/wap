"""Connecting, refreshing and disconnecting WhatsApp Business numbers."""

from __future__ import annotations

import logging
import secrets
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import get_settings
from app.core.crypto import decrypt, encrypt
from app.models.whatsapp_account import WhatsAppAccount
from app.services.whatsapp.graph import GraphClient, GraphError, exchange_code_for_token

log = logging.getLogger(__name__)


class AccountError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def public_base(request_base: str | None = None) -> str:
    return (get_settings().public_base_url or request_base or "").rstrip("/")


def webhook_url(account: WhatsAppAccount, base: str) -> str:
    return f"{base.rstrip('/')}/api/webhooks/whatsapp/{account.webhook_key}"


def platform_webhook_url(base: str) -> str:
    return f"{base.rstrip('/')}/api/webhooks/whatsapp"


def apply_phone_info(account: WhatsAppAccount, info: dict) -> None:
    account.display_phone_number = info.get("display_phone_number") or account.display_phone_number
    account.verified_name = info.get("verified_name") or account.verified_name
    account.quality_rating = info.get("quality_rating") or account.quality_rating or "UNKNOWN"
    account.name_status = info.get("name_status") or account.name_status
    account.messaging_limit = info.get("messaging_limit_tier") or account.messaging_limit


async def refresh_account(db: AsyncSession, account: WhatsAppAccount) -> None:
    """Re-read phone number status/quality from Meta. Marks the account errored if the token no longer works."""
    try:
        info = await GraphClient(decrypt(account.access_token_enc)).get_phone_number(account.phone_number_id)
    except GraphError as exc:
        if exc.is_auth_error:
            account.status, account.last_error = "error", str(exc)[:500]
            await db.commit()
        raise
    apply_phone_info(account, info)
    if account.status == "error":
        account.status, account.last_error = "connected", None
    account.last_synced_at = datetime.now(timezone.utc)
    await db.commit()


async def _claim_number(db: AsyncSession, tenant_id: uuid.UUID, phone_number_id: str) -> WhatsAppAccount | None:
    """Return the row to reuse for this number, or None if the number is free.

    The DB enforces one row per phone_number_id, so a number this workspace disconnected earlier is reused in place (its chats and
    contacts stay linked) instead of inserting a second row. A number that is live here or in another workspace raises 409."""
    existing = (await db.execute(select(WhatsAppAccount).where(WhatsAppAccount.phone_number_id == phone_number_id))).scalar_one_or_none()
    if existing is None:
        return None
    if existing.tenant_id == tenant_id and existing.status == "disconnected":
        return existing
    who = "this workspace" if existing.tenant_id == tenant_id else "another workspace"
    raise AccountError(f"This phone number is already connected to {who}.", 409)


async def connect_manual(db: AsyncSession, tenant_id: uuid.UUID, *, waba_id: str, phone_number_id: str, access_token: str,
                         app_secret: str | None, app_id: str | None, base_url: str) -> tuple[WhatsAppAccount, list[str]]:
    """Validate credentials against Meta, then store them encrypted. Returns (account, warnings)."""
    settings = get_settings()
    if not app_secret and not settings.meta_app_secret:
        raise AccountError("Meta App Secret is required — it is used to verify that webhooks really come from Meta.")
    reuse = await _claim_number(db, tenant_id, phone_number_id)

    client = GraphClient(access_token)
    try:
        info = await client.get_phone_number(phone_number_id)
    except GraphError as exc:
        raise AccountError(f"Meta rejected these credentials: {exc}", 400 if not exc.is_transient else 502) from exc

    account = reuse or WhatsAppAccount(tenant_id=tenant_id, phone_number_id=phone_number_id)
    account.waba_id = waba_id
    account.access_token_enc = encrypt(access_token)
    account.app_secret_enc = encrypt(app_secret) if app_secret else None
    account.webhook_key = secrets.token_urlsafe(24)
    account.verify_token = secrets.token_urlsafe(24)
    account.connection_type = "manual"
    account.status = "connected"
    account.last_error = None
    account.settings = {"app_id": app_id} if app_id else {}
    apply_phone_info(account, info)
    account.last_synced_at = datetime.now(timezone.utc)
    db.add(account)
    await db.flush()

    warnings: list[str] = []
    try:  # point this WABA's webhooks at our per-account URL. Not all tokens are allowed to; that's non-fatal.
        await client.subscribe_app(waba_id, callback_uri=webhook_url(account, base_url), verify_token=account.verify_token)
    except GraphError as exc:
        warnings.append(f"Couldn't auto-subscribe webhooks ({exc}). Add the callback URL and verify token in your Meta app's WhatsApp > Configuration.")
    await db.commit()
    return account, warnings


async def connect_embedded(db: AsyncSession, tenant_id: uuid.UUID, *, code: str, waba_id: str, phone_number_id: str | None, base_url: str,
                           coexistence: bool = False) -> tuple[WhatsAppAccount, list[str]]:
    """Meta Embedded Signup finish: exchange the code, subscribe the app, register the number.

    Coexistence (WhatsApp Business app onboarding): the number stays on the phone app too, so it is already registered and must not be
    registered again; Meta only returns the WABA id, and the app's contacts + chat history must be requested within 24h."""
    try:
        token = await exchange_code_for_token(code)
    except GraphError as exc:
        raise AccountError(f"Could not complete WhatsApp signup: {exc}", 400) from exc
    client = GraphClient(token)
    if not phone_number_id:
        try:
            numbers = await client.list_phone_numbers(waba_id)
        except GraphError as exc:
            raise AccountError(f"Signup finished but the WhatsApp account's numbers could not be read: {exc}", 502) from exc
        if not numbers:
            raise AccountError("Signup finished but no phone number was found on that WhatsApp account.", 400)
        phone_number_id = str(numbers[0]["id"])
    reuse = await _claim_number(db, tenant_id, phone_number_id)
    try:
        info = await client.get_phone_number(phone_number_id)
    except GraphError as exc:
        raise AccountError(f"Signup finished but the number could not be read: {exc}", 502) from exc

    pin = f"{secrets.randbelow(900000) + 100000}"
    account = reuse or WhatsAppAccount(tenant_id=tenant_id, phone_number_id=phone_number_id)
    account.waba_id = waba_id
    account.access_token_enc = encrypt(token)
    account.app_secret_enc = None
    account.webhook_key = secrets.token_urlsafe(24)
    account.verify_token = secrets.token_urlsafe(24)
    account.connection_type = "coexistence" if coexistence else "embedded"
    account.status = "connected"
    account.last_error = None
    account.settings = {} if coexistence else {"two_step_pin_enc": encrypt(pin)}
    apply_phone_info(account, info)
    account.last_synced_at = datetime.now(timezone.utc)
    db.add(account)
    await db.flush()

    warnings: list[str] = []
    try:
        await client.subscribe_app(waba_id)  # uses the platform app's own webhook config
    except GraphError as exc:
        warnings.append(f"Webhook subscription failed: {exc}")
    if coexistence:
        # Contacts first, then history (Meta's order). Each is one-shot: a failure here can't be retried without re-onboarding.
        sync: dict[str, str | None] = {}
        for sync_type, label in (("smb_app_state_sync", "Contacts"), ("history", "Chat history")):
            try:
                sync[sync_type] = await client.sync_business_app_data(phone_number_id, sync_type)
            except GraphError as exc:
                warnings.append(f"{label} import from the WhatsApp Business app failed: {exc}")
        account.settings = {**account.settings, "coexistence_sync": {"requested_at": datetime.now(timezone.utc).isoformat(), "request_ids": sync}}
        flag_modified(account, "settings")
    else:
        try:
            await client.register_phone(phone_number_id, pin)
        except GraphError as exc:
            if exc.code != 133016:  # already registered recently — fine
                warnings.append(f"Number registration: {exc}")
    await db.commit()
    return account, warnings


async def update_credentials(db: AsyncSession, account: WhatsAppAccount, *, access_token: str | None, app_secret: str | None, app_id: str | None) -> None:
    if access_token:
        try:
            await GraphClient(access_token).get_phone_number(account.phone_number_id)
        except GraphError as exc:
            raise AccountError(f"Meta rejected the new token: {exc}") from exc
        account.access_token_enc = encrypt(access_token)
        account.status, account.last_error = "connected", None
    if app_secret:
        account.app_secret_enc = encrypt(app_secret)
    if app_id is not None:
        account.settings = {**(account.settings or {}), "app_id": app_id}
        flag_modified(account, "settings")
    await db.commit()
