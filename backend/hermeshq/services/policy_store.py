from __future__ import annotations

from datetime import datetime

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.models.agent import Agent
from hermeshq.models.permission_policy import PermissionPolicy
from hermeshq.models.template import AgentTemplate
from hermeshq.models.user import User
from hermeshq.schemas.permission_policy import PermissionPolicyBase, PermissionPolicyCreate, PermissionPolicyUpdate
from hermeshq.services.audit import record_audit


def policy_ids(primary: str | None, extra: list[str] | None) -> list[str]:
    if extra is not None and not isinstance(extra, list):
        raise ValueError("Invalid policy list")
    ids = ([] if primary is None else [primary]) + (extra or [])
    if any(not isinstance(pid, str) or not pid.strip() for pid in ids):
        raise ValueError("Invalid permission policy reference")
    return list(dict.fromkeys(ids))


async def validate_assignments(db: AsyncSession, config: dict) -> None:
    try:
        ids = policy_ids(config.get("permission_policy_id"), config.get("permission_policy_ids"))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not ids:
        return
    statement = select(PermissionPolicy.id).where(PermissionPolicy.id.in_(ids)).order_by(PermissionPolicy.id)
    found = set(await db.scalars(statement.with_for_update(read=True)))
    if set(ids) != found:
        raise HTTPException(422, "Unknown permission policy")


async def policy_usage(db: AsyncSession, policy_id: str) -> dict[str, list[str]]:
    agents = await db.execute(select(Agent.name, Agent.permission_policy_id, Agent.permission_policy_ids))
    templates = await db.execute(select(AgentTemplate.name, AgentTemplate.config))
    return {
        "agents": sorted(name for name, primary, extra in agents if policy_id == primary or policy_id in (extra or [])),
        "templates": sorted(
            name
            for name, config in templates
            if policy_id == config.get("permission_policy_id")
            or policy_id in (config.get("permission_policy_ids") or [])
        ),
    }


def snapshot(policy: PermissionPolicy) -> dict:
    return PermissionPolicyBase.model_validate(policy, from_attributes=True).model_dump()


async def _audit(
    db: AsyncSession, actor: User | Agent, policy: PermissionPolicy, action: str, before: dict | None
) -> None:
    internal = isinstance(actor, Agent)
    await record_audit(
        db,
        action=f"policy.{action}",
        target_type="permission_policy",
        target_id=policy.id,
        target_name=policy.name,
        actor_id=None if internal else actor.id,
        actor_username=actor.name if internal else actor.username,
        actor_role="agent" if internal else actor.role,
        details={"agent_id": actor.id} if internal else {},
        old_value=before,
        new_value=None if action == "delete" else snapshot(policy),
    )


async def create(db: AsyncSession, actor: User | Agent, payload: PermissionPolicyCreate) -> PermissionPolicy:
    policy = PermissionPolicy(**payload.model_dump())
    db.add(policy)
    await db.flush()
    await _audit(db, actor, policy, "create", None)
    await db.commit()
    await db.refresh(policy)
    return policy


async def _locked(db: AsyncSession, actor: User | Agent, policy_id: str) -> PermissionPolicy:
    policy = await db.scalar(
        select(PermissionPolicy)
        .where(PermissionPolicy.id == policy_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if policy is None:
        raise HTTPException(404, "Policy not found")
    if isinstance(actor, Agent):
        await db.refresh(actor, ["permission_policy_id", "permission_policy_ids"])
        if policy_id in policy_ids(actor.permission_policy_id, actor.permission_policy_ids):
            raise HTTPException(403, "Agents cannot change their own policies")
    return policy


async def update(
    db: AsyncSession, actor: User | Agent, policy_id: str, payload: PermissionPolicyUpdate
) -> PermissionPolicy:
    policy = await _locked(db, actor, policy_id)
    if payload.expected_updated_at is not None and payload.expected_updated_at != policy.updated_at:
        raise HTTPException(409, "Policy changed. Refresh before saving.")
    before = snapshot(policy)
    next_values = dict(before)
    for key, value in payload.model_dump(exclude_unset=True, exclude={"expected_updated_at"}).items():
        if isinstance(value, dict):
            existing = before[key]
            if key == "network_rules" and (value.get("inherit") or ("deny_all" in value and existing.get("inherit"))):
                existing = {}
            value = {**existing, **value}
        next_values[key] = value
    try:
        checked = PermissionPolicyCreate.model_validate(next_values).model_dump()
    except ValidationError as exc:
        raise HTTPException(422, "Invalid permission rules") from exc
    for key, value in checked.items():
        if value != before[key]:
            setattr(policy, key, value)
    if checked != before:
        await _audit(db, actor, policy, "update", before)
    await db.commit()
    await db.refresh(policy)
    return policy


async def delete(db: AsyncSession, actor: User | Agent, policy_id: str) -> None:
    policy = await _locked(db, actor, policy_id)
    if policy.is_system:
        raise HTTPException(400, "System policies cannot be deleted")
    if any((await policy_usage(db, policy_id)).values()):
        raise HTTPException(409, "Policy in use by an agent or template")
    await _audit(db, actor, policy, "delete", snapshot(policy))
    await db.delete(policy)
    await db.commit()


async def restore(
    db: AsyncSession, actor: User, policy_id: str, previous: dict, expected_updated_at: datetime | None = None
) -> PermissionPolicy:
    policy = await _locked(db, actor, policy_id)
    if expected_updated_at is not None and policy.updated_at != expected_updated_at:
        raise HTTPException(409, "Policy changed. Refresh before restoring.")
    checked = PermissionPolicyCreate.model_validate(previous)
    before = snapshot(policy)
    for key, value in checked.model_dump().items():
        setattr(policy, key, value)
    await _audit(db, actor, policy, "update", before)
    await db.commit()
    await db.refresh(policy)
    return policy
