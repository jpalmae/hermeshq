from datetime import timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.core.security import ensure_agent_access, get_accessible_agent_ids, get_current_user
from hermeshq.database import get_db_session
from hermeshq.models.base import utcnow
from hermeshq.models.mobile import MobileDevice, MobileRead
from hermeshq.models.task import Task
from hermeshq.models.user import User
from hermeshq.services.mobile import alert_keys, alerts
from hermeshq.services.task_visibility import personal_chat_clause

router = APIRouter(prefix="/mobile", tags=["mobile"])


@router.get("/inbox")
async def inbox(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db_session)) -> list[dict]:
    agents = await get_accessible_agent_ids(db, user)
    at = func.coalesce(Task.completed_at, Task.queued_at)
    unread = and_(
        Task.status.in_(("failed", "completed")),
        Task.completed_at.is_not(None),
        or_(MobileRead.read_at.is_(None), Task.completed_at > MobileRead.read_at),
    )
    rows = (
        select(
            Task.id,
            Task.agent_id,
            Task.status,
            at.label("at"),
            func.left(func.coalesce(func.nullif(Task.response, ""), Task.prompt), 160).label("preview"),
            func.count().filter(unread).over(partition_by=Task.agent_id).label("unread"),
            func.row_number().over(partition_by=Task.agent_id, order_by=(at.desc(), Task.id.desc())).label("pos"),
        )
        .outerjoin(MobileRead, and_(MobileRead.user_id == user.id, MobileRead.agent_id == Task.agent_id))
        .where(Task.agent_id.in_(agents), personal_chat_clause(user.id))
        .subquery()
    )
    return [
        dict(r) for r in (await db.execute(select(rows).where(rows.c.pos == 1).order_by(rows.c.at.desc()))).mappings()
    ]


@router.post("/read/{task_id}")
async def mark_read(
    task_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db_session)
) -> dict:
    task = await db.scalar(select(Task).where(Task.id == task_id, personal_chat_clause(user.id)))
    if not task or not task.completed_at:
        raise HTTPException(404, "Message not found")
    await ensure_agent_access(db, user, task.agent_id)
    stmt = insert(MobileRead).values(user_id=user.id, agent_id=task.agent_id, read_at=task.completed_at)
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["user_id", "agent_id"],
            set_={"read_at": func.greatest(MobileRead.read_at, task.completed_at)},
        )
    )
    await db.commit()
    return {"ok": True}


@router.get("/alerts")
async def list_alerts(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db_session)) -> list[dict]:
    return await alerts(db, user)


class Device(BaseModel):
    token: str = Field(pattern=r"^(Expo|Exponent)PushToken\[[a-zA-Z0-9_-]{8,200}\]$")
    binding: UUID
    language: Literal["es", "en"]
    timezone: str = Field(max_length=80)
    start: int = Field(ge=0, le=23)
    end: int = Field(ge=0, le=23)
    critical_only: bool = False


@router.put("/device")
async def register(
    payload: Device, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db_session)
) -> dict:
    try:
        ZoneInfo(payload.timezone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise HTTPException(422, "Invalid timezone") from exc
    prefs = payload.model_dump(mode="json", exclude={"token"})
    values = {"user_id": user.id, "preferences": prefs, "expires_at": utcnow() + timedelta(days=30)}
    await db.execute(
        delete(MobileDevice).where(
            MobileDevice.user_id == user.id,
            MobileDevice.preferences["binding"].as_string() == str(payload.binding),
            MobileDevice.token != payload.token,
        )
    )
    existing = await db.get(MobileDevice, payload.token, with_for_update=True)
    if existing and existing.user_id == user.id and existing.preferences.get("binding") == str(payload.binding):
        values.update(observed=existing.observed, receipts=existing.receipts)
    else:
        values.update(observed=alert_keys(await alerts(db, user)), receipts={})
    stmt = insert(MobileDevice).values(token=payload.token, **values)
    await db.execute(stmt.on_conflict_do_update(index_elements=["token"], set_=values))
    await db.commit()
    return {"ok": True}


@router.delete("/device/{binding}")
async def unregister(
    binding: UUID, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db_session)
) -> dict:
    await db.execute(
        delete(MobileDevice).where(
            MobileDevice.user_id == user.id, MobileDevice.preferences["binding"].as_string() == str(binding)
        )
    )
    await db.commit()
    return {"ok": True}
