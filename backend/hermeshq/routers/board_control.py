from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.database import get_db_session
from hermeshq.models.agent import Agent
from hermeshq.models.board import BoardChannel, BoardTask
from hermeshq.routers.board import _channel_read, _nombres, _sincronizar_agentes, _tasks_read
from hermeshq.routers.internal_control import _get_control_agent, _log_control_action
from hermeshq.schemas.board import BoardChannelCreate, BoardMembers
from hermeshq.services import board, board_assigner
from hermeshq.services.board import Avisos, BoardError

logger = logging.getLogger(__name__)
control_router = APIRouter(prefix="/internal/control/board", tags=["internal-control-board"], include_in_schema=False)


def _http(exc: BoardError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"codigo": exc.codigo, "error": exc.mensaje})


async def _cerrar(request: Request, db: AsyncSession, avisos: Avisos) -> None:
    await db.commit()
    await avisos.publicar(getattr(request.app.state, "board_emisor", None))
    board_assigner.notify()


@control_router.get("/channels")
async def control_board_channels(
    _: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> list[dict]:
    canales = (await db.execute(select(BoardChannel).order_by(BoardChannel.name.asc()))).scalars().all()
    return [(await _channel_read(db, canal)).model_dump(mode="json") for canal in canales]


@control_router.post("/channels", status_code=status.HTTP_201_CREATED)
async def control_board_create_channel(
    payload: BoardChannelCreate,
    request: Request,
    agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    avisos = Avisos()
    try:
        canal, cambiados = await board.create_channel(
            db,
            name=payload.name,
            description=payload.description,
            slug=payload.slug,
            agent_ids=payload.agent_ids,
            user_ids=payload.user_ids,
            actor=agent,
            avisos=avisos,
        )
        await _cerrar(request, db, avisos)
    except BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await _sincronizar_agentes(request, cambiados)
    await _log_control_action(
        db,
        agent,
        event_type="hq_control.board.channel_created",
        message=f"board channel created: {canal.name}",
        details={"channel_id": canal.id, "slug": canal.slug},
    )
    return (await _channel_read(db, canal)).model_dump(mode="json")


@control_router.put("/channels/{channel_id}/agents")
async def control_board_set_agents(
    channel_id: str,
    payload: BoardMembers,
    request: Request,
    agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    avisos = Avisos()
    try:
        canal = await board.get_channel(db, channel_id)
        if canal is None:
            raise BoardError("canal_inexistente", "El canal no existe", 404)
        cambiados = await board.set_channel_agents(db, canal, payload.ids, actor=agent, avisos=avisos)
        await _cerrar(request, db, avisos)
    except BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await _sincronizar_agentes(request, cambiados)
    await _log_control_action(
        db,
        agent,
        event_type="hq_control.board.channel_agents_set",
        message=f"board channel agents set: {canal.name}",
        details={"channel_id": canal.id, "agent_ids": list(payload.ids)},
    )
    return (await _channel_read(db, canal)).model_dump(mode="json")


@control_router.get("/tasks")
async def control_board_tasks(
    channel_id: str | None = None,
    estado: str | None = None,
    limit: int = 50,
    _: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    condiciones = []
    if channel_id:
        condiciones.append(BoardTask.channel_id == channel_id)
    if estado:
        condiciones.append(BoardTask.status == estado)
    total = await db.scalar(select(func.count()).select_from(BoardTask).where(*condiciones))
    filas = await db.execute(
        select(BoardTask).where(*condiciones).order_by(BoardTask.number.desc()).limit(max(1, min(limit, 200)))
    )
    tareas = list(filas.scalars().all())
    nombres, _ = await _nombres(db, {t.assigned_agent_id for t in tareas if t.assigned_agent_id}, set())
    return {
        "total": int(total or 0),
        "tareas": [t.model_dump(mode="json") for t in await _tasks_read(db, tareas, nombres)],
    }


@control_router.post("/tasks/{task_id}/cancel")
async def control_board_cancel_task(
    task_id: str,
    request: Request,
    agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    avisos = Avisos()
    ejecucion: str | None = None
    try:
        task = await board.get_task(db, task_id)
        if task is None:
            raise BoardError("tarea_inexistente", "La tarea no existe", 404)
        ejecucion = await board.cancel(db, task, actor=agent, avisos=avisos)
        await _cerrar(request, db, avisos)
    except BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    if ejecucion:
        supervisor = getattr(request.app.state, "supervisor", None)
        if supervisor is not None:
            await supervisor.cancel_task(ejecucion)
    await _log_control_action(
        db,
        agent,
        event_type="hq_control.board.task_cancelled",
        message=f"board task cancelled: #{task.number} {task.title}",
        details={"task_id": task.id, "channel_id": task.channel_id},
    )
    return (await _tasks_read(db, [task], {}))[0].model_dump(mode="json")


@control_router.post("/tasks/{task_id}/requeue")
async def control_board_requeue_task(
    task_id: str,
    request: Request,
    agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    avisos = Avisos()
    try:
        task = await board.get_task(db, task_id)
        if task is None:
            raise BoardError("tarea_inexistente", "La tarea no existe", 404)
        task = await board.requeue(db, task, actor=agent, avisos=avisos)
        await _cerrar(request, db, avisos)
    except BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await _log_control_action(
        db,
        agent,
        event_type="hq_control.board.task_requeued",
        message=f"board task requeued: #{task.number} {task.title}",
        details={"task_id": task.id, "channel_id": task.channel_id},
    )
    return (await _tasks_read(db, [task], {}))[0].model_dump(mode="json")
