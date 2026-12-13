from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.models.public_chat import DeliveryTrace
from hermeshq.models.user import User
from hermeshq.schemas.delivery import DeliveryRead
from hermeshq.services.schedule_notifications import NOTIFICATION_DELIVERY_WINDOW


def record_event(trace: DeliveryTrace, stage: str, at: datetime, reason: str | None = None) -> bool:
    events = trace.events or {}
    if stage in events:
        return False
    if stage == "failed":
        if "received" in events or "read" in events:
            return False
        trace.failure = reason or "provider_error"
    trace.events = {**events, stage: at.isoformat()}
    return True


def delivery_read(trace: DeliveryTrace, recipient: str | None) -> DeliveryRead:
    events = trace.events or {}
    waiting = "expired" if datetime.now(UTC) - trace.created_at >= NOTIFICATION_DELIVERY_WINDOW else "pending"
    stage = next((s for s in ("read", "received", "failed", "sent", "ack") if s in events), waiting)
    return DeliveryRead(
        id=trace.id,
        task_id=trace.task_id,
        schedule_id=trace.schedule_id,
        origin=trace.origin,
        destination=trace.destination,
        recipient=recipient,
        created=trace.created_at,
        events=events,
        stage=stage,
        failure=trace.failure,
    )


async def list_deliveries(
    db: AsyncSession,
    agent_id: str,
    recipient_id: str | None,
    *,
    task_ids: list[str] | None = None,
    schedule_id: str | None = None,
    offset: int = 0,
    limit: int | None = None,
) -> list[DeliveryRead]:
    query = (
        select(DeliveryTrace, User.username)
        .outerjoin(User, DeliveryTrace.recipient_user_id == User.id)
        .where(DeliveryTrace.agent_id == agent_id)
        .order_by(DeliveryTrace.created_at.desc(), DeliveryTrace.id.desc())
    )
    if recipient_id is not None:
        query = query.where(DeliveryTrace.recipient_user_id == recipient_id)
    if task_ids is not None:
        query = query.where(DeliveryTrace.task_id.in_(task_ids))
    if schedule_id is not None:
        query = query.where(DeliveryTrace.schedule_id == schedule_id)
    rows = await db.execute(query.offset(offset).limit(limit))
    return [delivery_read(trace, user) for trace, user in rows]
