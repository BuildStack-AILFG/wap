"""Executor for AI tools: validate, check feature and role, run or ask for approval, always write an audit row.

Rules this module enforces (see docs/PHASE2A_PRO.md):
- `costly` tools never run directly. They create an approval; approving runs the stored action once.
- Every call writes one `ai_action_log` row with phone numbers and secrets masked. Callers never see raw exceptions.
- Handlers run inside a savepoint, so a failing handler cannot undo the approval lock or the log row.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_action import AiActionLog, AiPendingAction
from app.models.tenant import Tenant
from app.services import entitlements

log = logging.getLogger(__name__)

APPROVAL_TTL = timedelta(hours=24)
ROLE_RANK = {"agent": 1, "admin": 2, "owner": 3}
SENSITIVE_KEYS = {"phone", "to", "token", "api_key", "secret", "password", "access_token", "key"}
PHONE_RE = re.compile(r"\+?\d[\d\s\-]{7,}\d")

Risk = Literal["read", "write", "costly"]


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    risk: Risk
    input_model: type[BaseModel]
    handler: Callable[[AsyncSession, Tenant, BaseModel], Awaitable[dict]]
    feature: str | None = None
    min_role: Literal["agent", "admin"] = "agent"
    # describe(db, tenant, args) -> (human summary shown in the approval, estimated cost or None). Only used for approvals.
    describe: Callable[[AsyncSession, Tenant, BaseModel], Awaitable[tuple[str, str | None]]] | None = None
    # Runs after the action's own commit, e.g. to start a background job that must see the committed row.
    after_commit: Callable[[dict], None] | None = None
    # Phase 3A: for a costly tool, True means it may run now without a per-send approval (its own standing rules hold).
    # Anything else, including an exception in the check, falls back to the normal approval path.
    auto_check: Callable[[AsyncSession, Tenant, BaseModel], Awaitable[bool]] | None = None
    # Phase 3A: True for a handler that commits as it goes (it sends messages, and the messaging layer commits). Such a handler
    # runs without the savepoint; on failure its uncommitted work is rolled back instead.
    commits_inside: bool = False


@dataclass
class Actor:
    type: Literal["user", "ai", "system"]
    user_id: uuid.UUID | None = None
    role: str = "owner"


@dataclass
class ToolResult:
    ok: bool
    status: Literal["ok", "error", "pending_approval"]
    data: dict = field(default_factory=dict)
    error_code: str | None = None
    message: str | None = None
    approval_id: uuid.UUID | None = None


REGISTRY: dict[str, ToolSpec] = {}


def register(spec: ToolSpec) -> None:
    if spec.name in REGISTRY:
        raise RuntimeError(f"tool registered twice: {spec.name}")
    REGISTRY[spec.name] = spec


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _mask_text(text: str) -> str:
    def repl(m: re.Match) -> str:
        digits = re.sub(r"\D", "", m.group(0))
        return "*" * (len(digits) - 2) + digits[-2:]
    return PHONE_RE.sub(repl, text)


def mask_args(value: Any, _key: str = "") -> Any:
    """Copy of tool args safe to store: secrets replaced, phone numbers in text keep only their last two digits."""
    if isinstance(value, dict):
        return {k: ("***" if k.lower() in SENSITIVE_KEYS else mask_args(v, k)) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_args(v, _key) for v in value]
    if isinstance(value, str):
        return _mask_text(value)[:2000]
    return value


async def _commit(db: AsyncSession, tenant: Tenant) -> None:
    """Commit, then reload the tenant: a commit expires loaded objects, and reading an expired attribute is not allowed in async code."""
    await db.commit()
    await db.refresh(tenant)


async def _rollback(db: AsyncSession, tenant: Tenant) -> None:
    await db.rollback()
    await db.refresh(tenant)


async def _log(db: AsyncSession, tenant: Tenant, actor: Actor, tool: str, args: dict, status: str,
               error_code: str | None = None, approval_id: uuid.UUID | None = None) -> None:
    db.add(AiActionLog(tenant_id=tenant.id, actor_type=actor.type, actor_user_id=actor.user_id, tool=tool[:64],
                       args=mask_args(args or {}), status=status, error_code=error_code, approval_id=approval_id, created_at=_now()))


async def record_blocked(db: AsyncSession, tenant: Tenant, actor: Actor, tool: str, args: dict, code: str, message: str) -> ToolResult:
    """Public: log a call that was stopped before it ran (for example an attempt cap)."""
    return await _fail(db, tenant, actor, tool, args, code, message)


async def _fail(db: AsyncSession, tenant: Tenant, actor: Actor, tool: str, args: Any, code: str, message: str) -> ToolResult:
    await _log(db, tenant, actor, tool, args if isinstance(args, dict) else {}, "error", code)
    await _commit(db, tenant)
    return ToolResult(ok=False, status="error", error_code=code, message=message)


async def _run(db: AsyncSession, tenant: Tenant, actor: Actor, spec: ToolSpec, args: BaseModel, raw: dict,
               approval_id: uuid.UUID | None = None) -> ToolResult:
    try:
        if spec.commits_inside:
            data = await spec.handler(db, tenant, args)
        else:
            async with db.begin_nested():  # savepoint: a failing handler is undone, the outer transaction (locks, status) is not
                data = await spec.handler(db, tenant, args)
    except ToolError as exc:
        if spec.commits_inside:
            await db.rollback()
        await db.refresh(tenant)  # the savepoint rollback may have expired the tenant
        await _log(db, tenant, actor, spec.name, raw, "error", exc.code, approval_id)
        await _commit(db, tenant)
        return ToolResult(ok=False, status="error", error_code=exc.code, message=exc.message)
    except HTTPException as exc:
        detail = exc.detail.get("error", "Not allowed.") if isinstance(exc.detail, dict) else str(exc.detail)
        if spec.commits_inside:
            await db.rollback()
        await db.refresh(tenant)
        await _log(db, tenant, actor, spec.name, raw, "error", "not_allowed", approval_id)
        await _commit(db, tenant)
        return ToolResult(ok=False, status="error", error_code="not_allowed", message=detail)
    except Exception:
        if spec.commits_inside:
            await db.rollback()
        await db.refresh(tenant)
        log.exception("tool %s failed", spec.name)
        await _log(db, tenant, actor, spec.name, raw, "error", "internal", approval_id)
        await _commit(db, tenant)
        return ToolResult(ok=False, status="error", error_code="internal", message="Something went wrong. Nothing was changed.")
    await _log(db, tenant, actor, spec.name, raw, "ok", None, approval_id)
    await _commit(db, tenant)
    if spec.after_commit:
        spec.after_commit(data)
    return ToolResult(ok=True, status="ok", data=data)


async def execute(db: AsyncSession, tenant: Tenant, actor: Actor, tool_name: str, raw_args: dict | None, *,
                  force_approval: bool = False) -> ToolResult:
    """Run one tool. Never raises: every outcome is a ToolResult and an audit row."""
    raw = raw_args or {}
    spec = REGISTRY.get(tool_name)
    if spec is None:
        return await _fail(db, tenant, actor, tool_name, raw, "unknown_tool", "That action does not exist.")
    try:
        args = spec.input_model.model_validate(raw)
    except ValidationError:
        return await _fail(db, tenant, actor, spec.name, raw, "invalid_input", "Check the details and try again.")
    if spec.feature and not await entitlements.has_feature(db, tenant, spec.feature):
        return await _fail(db, tenant, actor, spec.name, raw, "feature_not_included", f"This action needs a plan that includes {spec.feature.replace('_', ' ')}.")
    if actor.type == "user" and ROLE_RANK.get(actor.role, 0) < ROLE_RANK[spec.min_role]:
        return await _fail(db, tenant, actor, spec.name, raw, "forbidden", "Your role cannot do this.")
    if spec.risk == "costly" and not force_approval and spec.auto_check is not None and await _auto_allowed(db, tenant, spec, args):
        return await _run(db, tenant, actor, spec, args, raw)
    if spec.risk == "costly" or force_approval:
        return await _request_approval(db, tenant, actor, spec, args, raw)
    return await _run(db, tenant, actor, spec, args, raw)


async def _auto_allowed(db: AsyncSession, tenant: Tenant, spec: ToolSpec, args: BaseModel) -> bool:
    try:
        return bool(await spec.auto_check(db, tenant, args))
    except Exception:  # noqa: BLE001 — a broken check must never run a send; the approval path is the safe default
        log.exception("auto_check for %s failed; asking for approval instead", spec.name)
        await db.rollback()
        await db.refresh(tenant)
        return False


async def _request_approval(db: AsyncSession, tenant: Tenant, actor: Actor, spec: ToolSpec, args: BaseModel, raw: dict) -> ToolResult:
    summary, cost = await spec.describe(db, tenant, args) if spec.describe else (f"Run {spec.name}", None)
    row = AiPendingAction(tenant_id=tenant.id, tool=spec.name, args=args.model_dump(mode="json"), summary=summary[:500],
                          estimated_cost=cost, status="pending", requested_by=actor.user_id, expires_at=_now() + APPROVAL_TTL)
    db.add(row)
    await db.flush()
    await _log(db, tenant, actor, spec.name, raw, "pending_approval", None, row.id)
    await _commit(db, tenant)
    return ToolResult(ok=True, status="pending_approval", approval_id=row.id, message=summary)


async def _locked(db: AsyncSession, tenant: Tenant, approval_id: uuid.UUID) -> AiPendingAction | None:
    return (await db.execute(select(AiPendingAction).where(AiPendingAction.id == approval_id, AiPendingAction.tenant_id == tenant.id)
                             .with_for_update())).scalar_one_or_none()


async def approve(db: AsyncSession, tenant: Tenant, approval_id: uuid.UUID, actor: Actor) -> ToolResult:
    """Run a pending action once. A second approve returns the first answer; expired or rejected actions never run."""
    row = await _locked(db, tenant, approval_id)
    if row is None:
        await _rollback(db, tenant)
        return ToolResult(ok=False, status="error", error_code="not_found", message="That approval does not exist.")
    if row.status == "executed":
        stored = dict(row.result or {})
        await _rollback(db, tenant)
        return ToolResult(ok=True, status="ok", data=stored, message="Already done.", approval_id=approval_id)
    if row.status == "approved":
        await _rollback(db, tenant)
        return ToolResult(ok=False, status="error", error_code="in_progress", message="This action is already running.", approval_id=approval_id)
    if row.status != "pending":
        current = row.status
        await _rollback(db, tenant)
        return ToolResult(ok=False, status="error", error_code="not_pending", message=f"This action is {current}.", approval_id=approval_id)
    if _now() > row.expires_at:
        row.status = "expired"
        await _commit(db, tenant)
        return ToolResult(ok=False, status="error", error_code="expired", message="This approval expired. Ask again to start over.", approval_id=approval_id)
    spec = REGISTRY.get(row.tool)
    if spec is not None and actor.type == "user" and ROLE_RANK.get(actor.role, 0) < ROLE_RANK[spec.min_role]:
        await _rollback(db, tenant)
        return ToolResult(ok=False, status="error", error_code="forbidden", message="Your role cannot approve this.", approval_id=approval_id)
    row.decided_by, row.decided_at = actor.user_id, _now()
    if spec is None:
        row.status, row.result = "failed", {"error": "unknown_tool"}
        await _commit(db, tenant)
        return ToolResult(ok=False, status="error", error_code="unknown_tool", message="That action no longer exists.", approval_id=approval_id)
    try:
        args = spec.input_model.model_validate(row.args)
    except ValidationError:
        row.status, row.result = "failed", {"error": "invalid_input"}
        await _commit(db, tenant)
        return ToolResult(ok=False, status="error", error_code="invalid_input", message="The stored details are no longer valid.", approval_id=approval_id)
    # Mark it "approved" and commit before running: releases the lock, and any second approve now sees "approved" and
    # is refused, so the action can never run twice.
    # Plain copies first: the commit below, and any commit inside the handler (commits_inside), expire the ORM row.
    row_id, raw_args = row.id, row.args or {}
    row.status = "approved"
    await _commit(db, tenant)
    result = await _run(db, tenant, actor, spec, args, raw_args, approval_id=approval_id)
    row = await db.get(AiPendingAction, row_id)
    row.status = "executed" if result.ok else "failed"
    row.result = result.data if result.ok else {"error": result.error_code, "message": result.message}
    await _commit(db, tenant)
    result.approval_id = row.id
    return result


async def reject(db: AsyncSession, tenant: Tenant, approval_id: uuid.UUID, actor: Actor) -> ToolResult:
    row = await _locked(db, tenant, approval_id)
    if row is None:
        await _rollback(db, tenant)
        return ToolResult(ok=False, status="error", error_code="not_found", message="That approval does not exist.")
    if row.status == "rejected":
        await _rollback(db, tenant)
        return ToolResult(ok=True, status="ok", message="Already rejected.", approval_id=approval_id)
    if row.status != "pending":
        current = row.status
        await _rollback(db, tenant)
        return ToolResult(ok=False, status="error", error_code="not_pending", message=f"This action is {current}.", approval_id=approval_id)
    row.status, row.decided_by, row.decided_at = "rejected", actor.user_id, _now()
    await _log(db, tenant, actor, row.tool, row.args or {}, "rejected", None, row.id)
    await _commit(db, tenant)
    return ToolResult(ok=True, status="ok", message="Rejected. Nothing was sent.", approval_id=approval_id)
