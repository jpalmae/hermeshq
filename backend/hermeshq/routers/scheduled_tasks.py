import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import false, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.core.security import ensure_agent_access, get_accessible_agent_ids, get_current_user, is_admin
from hermeshq.database import get_db_session
from hermeshq.models.activity import ActivityLog
from hermeshq.models.bot_channel import BotChannel
from hermeshq.models.public_chat import PublicChatApiKey, PublicChatNotification
from hermeshq.models.scheduled_task import ScheduledTask
from hermeshq.models.task import Task
from hermeshq.models.user import User
from hermeshq.schemas.scheduled_task import (
    ScheduledTaskApprove,
    ScheduledTaskCreate,
    ScheduledTaskDelivery,
    ScheduledTaskRead,
    ScheduledTaskUpdate,
)
from hermeshq.services.cron_schedule import (
    CronScheduleError,
    build_scheduled_prompt,
    cambia_la_definicion,
    compute_next_run,
    scheduled_task_metadata,
)
from hermeshq.services.delivery import list_deliveries
from hermeshq.services.schedule_notifications import resolver_claves_entrega

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/scheduled-tasks", tags=["scheduled-tasks"])


def _compute_next_run(expression: str, timezone_name: str | None) -> datetime:
    try:
        return compute_next_run(expression, timezone_name)
    except CronScheduleError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _ensure_can_manage(item: ScheduledTask, current_user: User) -> None:
    if is_admin(current_user):
        return
    if not item.owner_user_id or item.owner_user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="Solo quien creó esta programación o un administrador puede modificarla.",
        )


def _requires_reapproval(item: ScheduledTask, changes: dict, current_user: User) -> bool:
    if is_admin(current_user) or item.approval_status != "approved":
        return False
    if changes.get("timezone") and changes["timezone"] != item.timezone:
        return True
    if "prompt" in changes and changes["prompt"] is not None and changes["prompt"] != item.prompt:
        return True
    if "output_format" in changes and (changes["output_format"] or None) != (
        getattr(item, "output_format", None) or None
    ):
        return True
    expression = changes.get("cron_expression")
    return expression is not None and " ".join(expression.split()) != " ".join(item.cron_expression.split())


def _evento_de_actualizacion(campos: list[str], enabled: bool) -> str:
    if campos == ["enabled"]:
        return "schedule.enabled" if enabled else "schedule.disabled"
    return "schedule.updated"


async def create_scheduled_task_record(
    db: AsyncSession,
    payload: ScheduledTaskCreate,
    owner_user_id: str | None,
) -> ScheduledTask:
    item = ScheduledTask(
        **payload.model_dump(),
        owner_user_id=owner_user_id,
        next_run=_compute_next_run(payload.cron_expression, payload.timezone),
    )
    if item.notify_public_chat and not (await _destinations(db, item))[1]:
        raise HTTPException(status_code=409, detail="No active chat destination for this schedule owner")
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.get("", response_model=list[ScheduledTaskRead])
async def list_scheduled_tasks(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> list[ScheduledTaskRead]:
    statement = select(ScheduledTask).order_by(ScheduledTask.created_at.asc())
    if not is_admin(current_user):
        accessible_ids = await get_accessible_agent_ids(db, current_user)
        statement = (
            statement.where(ScheduledTask.agent_id.in_(accessible_ids), ScheduledTask.owner_user_id == current_user.id)
            if accessible_ids
            else statement.where(false())
        )
    result = await db.execute(statement)
    return [ScheduledTaskRead.model_validate(item) for item in result.scalars().all()]


@router.get("/preview")
async def preview_schedule(cron: str, timezone: str, _: User = Depends(get_current_user)) -> list[datetime]:
    first = _compute_next_run(cron, timezone)
    second = compute_next_run(cron, timezone, first)
    return [first, second, compute_next_run(cron, timezone, second)]


async def _destinations(db: AsyncSession, item: ScheduledTask) -> tuple[str | None, list[str]]:
    owner = await db.get(User, item.owner_user_id) if item.owner_user_id else None
    if not owner or not owner.is_active:
        return None, []
    keys = await resolver_claves_entrega(db, owner, item.agent_id, "cron", schedule=item)
    destinations = []
    for key in keys:
        channel = await db.get(BotChannel, key.bot_channel_id) if key.bot_channel_id else None
        if not channel or channel.is_active:
            destinations.append(f"{channel.display_name if channel else 'Chat'} · {key.label}")
    return owner.username, destinations


@router.get("/{scheduled_task_id}/activity")
async def schedule_activity(
    scheduled_task_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    item = await db.get(ScheduledTask, scheduled_task_id)
    if not item:
        raise HTTPException(status_code=404, detail="Scheduled task not found")
    await ensure_agent_access(db, current_user, item.agent_id)
    _ensure_can_manage(item, current_user)
    owner, destinations = await _destinations(db, item)
    choices = []
    if owner:
        rows = await db.execute(
            select(PublicChatApiKey.id, PublicChatApiKey.label, BotChannel.display_name)
            .outerjoin(BotChannel, BotChannel.id == PublicChatApiKey.bot_channel_id)
            .where(
                PublicChatApiKey.agent_id == item.agent_id,
                PublicChatApiKey.bound_user_id == item.owner_user_id,
                PublicChatApiKey.is_active.is_(True),
                or_(PublicChatApiKey.bot_channel_id.is_(None), BotChannel.is_active.is_(True)),
            )
            .order_by(PublicChatApiKey.label)
        )
        choices = [{"id": key_id, "label": f"{channel or 'Chat'} · {label}"} for key_id, label, channel in rows]
    tasks = (
        await db.scalars(
            select(Task)
            .where(Task.agent_id == item.agent_id, Task.metadata_json["scheduled_task_id"].as_string() == item.id)
            .order_by(Task.queued_at.desc())
            .limit(20)
        )
    ).all()
    ids = [t.id for t in tasks]
    recipient = None if is_admin(current_user) else current_user.id
    deliveries = await list_deliveries(db, item.agent_id, recipient, task_ids=ids, schedule_id=item.id)
    notifications = (
        await db.scalars(
            select(PublicChatNotification).where(
                PublicChatNotification.agent_id == item.agent_id,
                PublicChatNotification.schedule_id == item.id,
                PublicChatNotification.task_id.in_(ids),
                PublicChatNotification.recipient_user_id == recipient if recipient else True,
            )
        )
    ).all()
    skipped = (
        await db.scalars(
            select(ActivityLog)
            .where(
                ActivityLog.agent_id == item.agent_id,
                ActivityLog.event_type.in_(["schedule.skipped_overlap", "schedule.skipped_misfire"]),
                ActivityLog.details["schedule_id"].as_string() == item.id,
            )
            .order_by(ActivityLog.created_at.desc())
            .limit(20)
        )
    ).all()
    return {
        "owner": owner,
        "destinations": destinations,
        "choices": choices,
        "delivery_key_id": item.delivery_key_id,
        "skipped": [
            {"reason": s.event_type, "at": s.created_at, "expected": s.details.get("fire_at")} for s in skipped
        ],
        "runs": [
            {
                "id": task.id,
                "expected": (task.metadata_json or {}).get("scheduled_fire_at"),
                "queued": task.queued_at,
                "started": task.started_at,
                "finished": task.completed_at,
                "status": "partial" if (task.metadata_json or {}).get("resultado_incompleto") else task.status,
                "deliveries": [d for d in deliveries if d.task_id == task.id],
                "manual_web": bool(
                    (task.metadata_json or {}).get("manual_trigger")
                    and not (task.metadata_json or {}).get("solicitado_desde_chat")
                ),
                "notifications": [
                    {"status": n.status, "created": n.created_at, "received": n.delivered_at}
                    for n in notifications
                    if n.task_id == task.id
                ],
            }
            for task in tasks
        ],
    }


@router.post("", response_model=ScheduledTaskRead, status_code=status.HTTP_201_CREATED)
async def create_scheduled_task(
    payload: ScheduledTaskCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> ScheduledTaskRead:
    await ensure_agent_access(db, current_user, payload.agent_id)
    item = await create_scheduled_task_record(db, payload, current_user.id)
    return ScheduledTaskRead.model_validate(item)


@router.put("/{scheduled_task_id}", response_model=ScheduledTaskRead)
async def update_scheduled_task(
    scheduled_task_id: str,
    payload: ScheduledTaskUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> ScheduledTaskRead:
    item = await db.get(ScheduledTask, scheduled_task_id)
    if not item:
        raise HTTPException(status_code=404, detail="Scheduled task not found")
    await ensure_agent_access(db, current_user, item.agent_id)
    _ensure_can_manage(item, current_user)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("notify_public_chat") and not (await _destinations(db, item))[1]:
        raise HTTPException(status_code=409, detail="No active chat destination for this schedule owner")
    reapproval = _requires_reapproval(item, changes, current_user)
    if item.approval_status == "pending" and changes.get("enabled"):
        raise HTTPException(status_code=400, detail="This schedule is pending approval; approve it first")
    if "timezone" in changes and changes["timezone"] is None:
        changes.pop("timezone")
    new_expression = changes.get("cron_expression") or item.cron_expression
    new_timezone = changes.get("timezone") or item.timezone
    next_run = (
        _compute_next_run(new_expression, new_timezone)
        if "cron_expression" in changes or "timezone" in changes
        else None
    )
    nueva_version = cambia_la_definicion(item, changes)
    campos = sorted(field for field, value in changes.items() if getattr(item, field, None) != value)
    for field, value in changes.items():
        setattr(item, field, value)
    if nueva_version:
        item.definition_version = int(item.definition_version or 1) + 1
    if next_run:
        item.next_run = next_run
    if reapproval:
        item.approval_status = "pending"
        item.approval_code = None
        item.enabled = False
    if campos or reapproval:
        db.add(
            ActivityLog(
                agent_id=item.agent_id,
                event_type=_evento_de_actualizacion(campos, bool(item.enabled)),
                message=item.name,
                details={
                    "schedule_id": item.id,
                    "actor_user_id": current_user.id,
                    "channel": "web",
                    "fields": campos,
                    "requires_reapproval": reapproval,
                    "definition_version": item.definition_version,
                },
            )
        )
    await db.commit()
    await db.refresh(item)
    return ScheduledTaskRead.model_validate(item)


@router.patch("/{scheduled_task_id}", response_model=ScheduledTaskRead)
async def update_scheduled_task_delivery(
    scheduled_task_id: str,
    payload: ScheduledTaskDelivery,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> ScheduledTaskRead:
    item = await db.get(ScheduledTask, scheduled_task_id)
    if not item:
        raise HTTPException(status_code=404, detail="Scheduled task not found")
    await ensure_agent_access(db, current_user, item.agent_id)
    _ensure_can_manage(item, current_user)
    clave_id = (payload.delivery_key_id or "").strip() or None
    if clave_id:
        clave = await db.get(PublicChatApiKey, clave_id)
        canal = await db.get(BotChannel, clave.bot_channel_id) if clave and clave.bot_channel_id else None
        if (
            clave is None
            or not clave.is_active
            or (canal is not None and not canal.is_active)
            or clave.agent_id != item.agent_id
            or not item.owner_user_id
            or clave.bound_user_id != item.owner_user_id
        ):
            raise HTTPException(
                status_code=422,
                detail="La clave debe estar activa, ser del mismo agente y estar fija al dueño de la programación.",
            )
    anterior = item.delivery_key_id
    item.delivery_key_id = clave_id
    if anterior != clave_id:
        db.add(
            ActivityLog(
                agent_id=item.agent_id,
                event_type="schedule.delivery_changed",
                message=item.name,
                details={
                    "schedule_id": item.id,
                    "actor_user_id": current_user.id,
                    "delivery_key_id": clave_id,
                    "previous_delivery_key_id": anterior,
                },
            )
        )
    await db.commit()
    await db.refresh(item)
    return ScheduledTaskRead.model_validate(item)


@router.post("/{scheduled_task_id}/run", response_model=ScheduledTaskRead, status_code=status.HTTP_202_ACCEPTED)
async def run_scheduled_task_now(
    scheduled_task_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> ScheduledTaskRead:
    item = await db.get(ScheduledTask, scheduled_task_id)
    if not item:
        raise HTTPException(status_code=404, detail="Scheduled task not found")
    await ensure_agent_access(db, current_user, item.agent_id)
    _ensure_can_manage(item, current_user)
    if item.approval_status == "pending":
        raise HTTPException(status_code=400, detail="This schedule is pending approval; approve it first")

    from hermeshq.models.agent import Agent

    agente = await db.get(Agent, item.agent_id)
    if not agente or agente.is_archived:
        raise HTTPException(status_code=409, detail="The agent is unavailable")
    task = Task(
        agent_id=item.agent_id,
        title=item.name,
        prompt=build_scheduled_prompt(item),
        created_by_user_id=item.owner_user_id,
        metadata_json=scheduled_task_metadata(
            item, manual=True, workspace_path=getattr(agente, "workspace_path", None)
        ),
    )
    db.add(task)
    await db.flush()
    db.add(
        ActivityLog(
            agent_id=item.agent_id,
            task_id=task.id,
            event_type="schedule.triggered",
            message=f"{item.name} (manual)",
            details={"schedule_id": item.id, "manual": True},
        )
    )
    await db.commit()
    await db.refresh(item)

    supervisor = getattr(request.app.state, "supervisor", None)
    if supervisor:
        await supervisor.submit_task(task.id)

    result = ScheduledTaskRead.model_validate(item)
    result.execution_task_id = task.id
    return result


@router.post("/{scheduled_task_id}/approve", response_model=ScheduledTaskRead)
async def approve_scheduled_task(
    scheduled_task_id: str,
    payload: ScheduledTaskApprove,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> ScheduledTaskRead:
    item = await db.get(ScheduledTask, scheduled_task_id, with_for_update=True)
    if not item:
        raise HTTPException(status_code=404, detail="Scheduled task not found")
    await ensure_agent_access(db, current_user, item.agent_id)
    if item.approval_status != "pending":
        raise HTTPException(status_code=409, detail="Schedule is not pending approval")
    if item.owner_user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Only the user who requested this schedule can approve it")
    formato = getattr(item, "output_format", None) or None
    if item.notify_public_chat:
        _, destinations = await _destinations(db, item)
        if not destinations or (
            payload.destinations is not None and sorted(payload.destinations) != sorted(destinations)
        ):
            raise HTTPException(status_code=409, detail="Review the updated delivery destination before approving")
    if formato and payload.output_format is None and payload.prompt == item.prompt:
        raise HTTPException(
            status_code=409,
            detail="Esta programación tiene un formato de salida que esta pantalla no muestra: apruébala desde el chat "
            "con «aprobar CÓDIGO», donde ves el prompt y el formato completos.",
        )
    if (
        payload.prompt != item.prompt
        or " ".join(payload.cron_expression.split()) != item.cron_expression
        or (payload.output_format or None) != formato
        or (payload.timezone is not None and payload.timezone != item.timezone)
        or (payload.definition_version is not None and payload.definition_version != item.definition_version)
        or (payload.updated_at is not None and payload.updated_at != item.updated_at)
    ):
        raise HTTPException(
            status_code=409, detail="The schedule changed after you reviewed it; reload and review again"
        )
    item.approval_status = "approved"
    item.approval_code = None
    item.enabled = True
    item.next_run = _compute_next_run(item.cron_expression, item.timezone)
    from hermeshq.services.reemplazo_cron import aplicar_reemplazo

    await aplicar_reemplazo(db, item, current_user.id)
    db.add(
        ActivityLog(
            agent_id=item.agent_id,
            event_type="schedule.approved",
            message=item.name,
            details={"schedule_id": item.id, "approved_by": current_user.id},
        )
    )
    await db.commit()
    await db.refresh(item)
    return ScheduledTaskRead.model_validate(item)


@router.delete("/{scheduled_task_id}", status_code=204)
async def delete_scheduled_task(
    scheduled_task_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
):
    item = await db.get(ScheduledTask, scheduled_task_id)
    if not item:
        raise HTTPException(status_code=404, detail="Scheduled task not found")
    await ensure_agent_access(db, current_user, item.agent_id)
    _ensure_can_manage(item, current_user)
    db.add(
        ActivityLog(
            agent_id=item.agent_id,
            event_type="schedule.deleted",
            message=item.name,
            details={
                "schedule_id": item.id,
                "actor_user_id": current_user.id,
                "channel": "web",
                "owner_user_id": item.owner_user_id,
                "approval_status": item.approval_status,
            },
        )
    )
    await db.delete(item)
    await db.commit()
