from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.core.security import get_accessible_agent_ids, get_current_user, is_admin, require_admin
from hermeshq.database import get_db_session
from hermeshq.models.agent import Agent
from hermeshq.models.audit_log import AuditLog
from hermeshq.models.permission_policy import PermissionPolicy
from hermeshq.models.user import User
from hermeshq.schemas.permission_policy import (
    PermissionPolicyCreate,
    PermissionPolicyRead,
    PermissionPolicyUpdate,
)
from hermeshq.services import policy_store

router = APIRouter(prefix="/permission-policies", tags=["permission-policies"])


async def _visible_ids(db: AsyncSession, user: User) -> set[str]:
    agents = await get_accessible_agent_ids(db, user)
    rows = await db.execute(select(Agent.permission_policy_id, Agent.permission_policy_ids).where(Agent.id.in_(agents)))
    return {pid for primary, extra in rows for pid in [primary, *(extra or [])] if pid}


@router.get("", response_model=list[PermissionPolicyRead])
async def list_policies(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> list[PermissionPolicy]:
    stmt = select(PermissionPolicy).order_by(PermissionPolicy.is_system.desc(), PermissionPolicy.name.asc())
    if not is_admin(current_user):
        stmt = stmt.where(PermissionPolicy.id.in_(await _visible_ids(db, current_user)))
    result = await db.execute(stmt)
    return list(result.scalars().all())


@router.post("", response_model=PermissionPolicyRead, status_code=201)
async def create_policy(
    payload: PermissionPolicyCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> PermissionPolicy:
    if not is_admin(current_user):
        raise HTTPException(status_code=403, detail="Admin only")
    return await policy_store.create(db, current_user, payload)


@router.get("/{policy_id}", response_model=PermissionPolicyRead)
async def get_policy(
    policy_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> PermissionPolicy:
    if not is_admin(current_user) and policy_id not in await _visible_ids(db, current_user):
        raise HTTPException(404, "Policy not found")
    policy = await db.get(PermissionPolicy, policy_id)
    if not policy:
        raise HTTPException(status_code=404, detail="Policy not found")
    return policy


@router.put("/{policy_id}", response_model=PermissionPolicyRead)
async def update_policy(
    policy_id: str,
    payload: PermissionPolicyUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> PermissionPolicy:
    if not is_admin(current_user):
        raise HTTPException(status_code=403, detail="Admin only")
    return await policy_store.update(db, current_user, policy_id, payload)


@router.delete("/{policy_id}", status_code=204)
async def delete_policy(
    policy_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> None:
    if not is_admin(current_user):
        raise HTTPException(status_code=403, detail="Admin only")
    await policy_store.delete(db, current_user, policy_id)


@router.get("/{policy_id}/impact")
async def policy_impact(
    policy_id: str, _: User = Depends(require_admin), db: AsyncSession = Depends(get_db_session)
) -> dict:
    if not await db.get(PermissionPolicy, policy_id):
        raise HTTPException(404, "Policy not found")
    versions = await db.scalars(
        select(AuditLog)
        .where(
            AuditLog.target_type == "permission_policy",
            AuditLog.target_id == policy_id,
            AuditLog.action == "policy.update",
        )
        .order_by(AuditLog.created_at.desc())
        .limit(25)
    )
    return {
        **await policy_store.policy_usage(db, policy_id),
        "history": [
            {"id": item.id, "at": item.created_at, "actor": item.actor_username, "previous": item.old_value}
            for item in versions
            if item.old_value
        ],
    }


@router.post("/{policy_id}/restore/{version_id}", response_model=PermissionPolicyRead)
async def restore_policy(
    policy_id: str,
    version_id: str,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
    expected_updated_at: datetime | None = None,
) -> PermissionPolicy:
    version = await db.get(AuditLog, version_id)
    if (
        not version
        or version.target_id != policy_id
        or version.target_type != "permission_policy"
        or version.action != "policy.update"
        or not version.old_value
    ):
        raise HTTPException(404, "Version not found")
    return await policy_store.restore(db, current_user, policy_id, version.old_value, expected_updated_at)
