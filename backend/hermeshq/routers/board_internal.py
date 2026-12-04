from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.database import get_db_session
from hermeshq.models.agent import Agent
from hermeshq.models.board import BoardChannel, BoardTask
from hermeshq.schemas.board import (
    BoardMessageInternal,
    BoardPostRead,
    BoardReasonInternal,
    BoardResultInternal,
    BoardTaskCreateInternal,
    BoardTaskDetail,
)
from hermeshq.services import board, board_assigner
from hermeshq.services.board import Avisos, BoardError
from hermeshq.services.credencial_agente import credencial_valida
from hermeshq.services.external_actions import ExternalActionDenied, require_live_attempt

logger = logging.getLogger(__name__)
internal_router = APIRouter(prefix="/internal/control/board", tags=["internal-board"], include_in_schema=False)


async def agente_autenticado(
    request: Request,
    db: AsyncSession = Depends(get_db_session),
) -> Agent:
    agent_id = request.headers.get("X-HermesHQ-Agent-ID", "")
    token = request.headers.get("X-HermesHQ-Agent-Token", "")
    if not await credencial_valida(db, agent_id, token, origen="board", cabeceras=request.headers):
        raise HTTPException(status_code=401, detail="Invalid agent credentials")
    agent = await db.get(Agent, agent_id)
    if agent is None or agent.is_archived:
        raise HTTPException(status_code=401, detail="Unknown agent")
    return agent


def _http(exc: BoardError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"codigo": exc.codigo, "error": exc.mensaje})


async def _canal_del_agente(db: AsyncSession, agent: Agent, referencia: str) -> BoardChannel:
    referencia = referencia.strip()
    canal = await board.get_channel_by_slug(db, referencia) or await board.get_channel(db, referencia)
    if canal is None:
        raise BoardError("canal_inexistente", "El canal no existe", 404)
    return await board.require_agent_member(db, agent.id, canal.id)


def _es_id(valor: str) -> bool:
    return len(valor) == 36 and valor.count("-") == 4


async def _tarea_del_agente(db: AsyncSession, agent: Agent, referencia: str, canal_ref: str | None = None) -> BoardTask:
    referencia = referencia.strip().lstrip("#")
    task = await board.get_task(db, referencia) if _es_id(referencia) else None
    if task is None and referencia.isdigit():
        canales = (
            [await _canal_del_agente(db, agent, canal_ref)] if canal_ref else await board.agent_channels(db, agent.id)
        )
        for canal in canales:
            task = await db.scalar(
                select(BoardTask).where(BoardTask.channel_id == canal.id, BoardTask.number == int(referencia))
            )
            if task is not None:
                break
    if task is None:
        raise BoardError("tarea_inexistente", "No se encontró la tarea en tus canales", 404)
    await board.require_agent_member(db, agent.id, task.channel_id)
    return task


async def _intento_vivo(db: AsyncSession, request: Request, agent: Agent, task: BoardTask) -> None:
    if task.assigned_agent_id != agent.id or not task.last_execution_task_id:
        raise BoardError("no_asignada", "Esta tarea no está asignada a este agente", 403)
    try:
        await require_live_attempt(db, request.headers, agent_id=agent.id, task_id=task.last_execution_task_id)
    except ExternalActionDenied as exc:
        raise BoardError("intento_no_vigente", "La ejecución de esta tarea ya no está vigente", 403) from exc


async def _detalle(db: AsyncSession, task: BoardTask) -> BoardTaskDetail:
    from hermeshq.routers.board import _nombres, _tasks_read

    posts = await board.posts_of(db, task.id)
    nombres_agentes, nombres_usuarios = await _nombres(
        db,
        {p.author_agent_id for p in posts if p.author_agent_id}
        | ({task.assigned_agent_id} if task.assigned_agent_id else set()),
        {p.author_user_id for p in posts if p.author_user_id},
    )
    lectura = (await _tasks_read(db, [task], nombres_agentes))[0]
    return BoardTaskDetail(
        **lectura.model_dump(),
        posts=[
            BoardPostRead(
                id=p.id,
                board_task_id=p.board_task_id,
                author_type=p.author_type,
                author_user_id=p.author_user_id,
                author_agent_id=p.author_agent_id,
                author_name=nombres_agentes.get(p.author_agent_id or "")
                or nombres_usuarios.get(p.author_user_id or ""),
                kind=p.kind,
                body=p.body,
                created_at=p.created_at,
            )
            for p in posts
        ],
    )


async def _publicar_y_commit(request: Request, db: AsyncSession, avisos: Avisos) -> None:
    await db.commit()
    await avisos.publicar(getattr(request.app.state, "board_emisor", None))
    board_assigner.notify()


@internal_router.get("/canales")
async def canales(
    agent: Agent = Depends(agente_autenticado),
    db: AsyncSession = Depends(get_db_session),
) -> list[dict]:
    canales = await board.agent_channels(db, agent.id)
    ids = [c.id for c in canales]
    conteos: dict[str, dict[str, int]] = {i: {} for i in ids}
    if ids:
        filas = await db.execute(
            select(BoardTask.channel_id, BoardTask.status, func.count())
            .where(BoardTask.channel_id.in_(ids))
            .group_by(BoardTask.channel_id, BoardTask.status)
        )
        for channel_id, estado, total in filas.all():
            conteos[channel_id][estado] = int(total)
    return [
        {
            "id": c.id,
            "slug": c.slug,
            "name": c.name,
            "description": c.description,
            "tareas": conteos[c.id],
        }
        for c in canales
    ]


@internal_router.get("/tareas")
async def tareas(
    canal: str | None = None,
    estado: str | None = None,
    numero: int | None = None,
    limite: int = 20,
    agent: Agent = Depends(agente_autenticado),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    from hermeshq.routers.board import _nombres, _tasks_read

    try:
        canales = [await _canal_del_agente(db, agent, canal)] if canal else await board.agent_channels(db, agent.id)
    except BoardError as exc:
        raise _http(exc) from exc
    ids = [c.id for c in canales]
    condiciones = [BoardTask.channel_id.in_(ids)] if ids else [func.false()]
    if estado:
        condiciones.append(BoardTask.status == estado)
    elif numero is None:
        condiciones.append(BoardTask.status.not_in(("done", "failed", "cancelled")))
    if numero is not None:
        condiciones.append(BoardTask.number == numero)
    filas = await db.execute(
        select(BoardTask).where(*condiciones).order_by(BoardTask.number.desc()).limit(max(1, min(limite, 100)))
    )
    listado = list(filas.scalars().all())
    nombres, _ = await _nombres(db, {t.assigned_agent_id for t in listado if t.assigned_agent_id}, set())
    return {"tareas": [t.model_dump(mode="json") for t in await _tasks_read(db, listado, nombres)]}


@internal_router.get("/tareas/{task_id}")
async def ver_tarea(
    task_id: str,
    agent: Agent = Depends(agente_autenticado),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    try:
        task = await _tarea_del_agente(db, agent, task_id)
        return (await _detalle(db, task)).model_dump(mode="json")
    except BoardError as exc:
        raise _http(exc) from exc


@internal_router.post("/tareas", status_code=201)
async def crear_tarea(
    payload: BoardTaskCreateInternal,
    request: Request,
    agent: Agent = Depends(agente_autenticado),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    from hermeshq.routers.board import _tasks_read

    avisos = Avisos()
    try:
        canal = await _canal_del_agente(db, agent, payload.canal)
        dependencias = [(await _tarea_del_agente(db, agent, ref, canal.slug)).id for ref in payload.depende_de]
        task = await board.create_task(
            db,
            canal,
            title=payload.titulo,
            body=payload.descripcion,
            priority=payload.prioridad,
            depends_on=dependencias,
            creator_agent=agent,
            avisos=avisos,
        )
        await _publicar_y_commit(request, db, avisos)
    except BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    return (await _tasks_read(db, [task], {}))[0].model_dump(mode="json")


@internal_router.post("/tareas/{task_id}/publicar", status_code=201)
async def publicar(
    task_id: str,
    payload: BoardMessageInternal,
    request: Request,
    agent: Agent = Depends(agente_autenticado),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    avisos = Avisos()
    try:
        task = await _tarea_del_agente(db, agent, task_id)
        await _intento_vivo(db, request, agent, task)
        post = await board.add_post(db, task, kind="update", body=payload.mensaje, author_agent=agent, avisos=avisos)
        await _publicar_y_commit(request, db, avisos)
    except BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    return {"success": True, "id": post.id, "tarea": task.id, "numero": task.number, "estado": task.status}


@internal_router.post("/tareas/{task_id}/bloquear")
async def bloquear(
    task_id: str,
    payload: BoardReasonInternal,
    request: Request,
    agent: Agent = Depends(agente_autenticado),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    avisos = Avisos()
    try:
        task = await _tarea_del_agente(db, agent, task_id)
        await _intento_vivo(db, request, agent, task)
        task = await board.block(db, task, payload.motivo, actor_agent=agent, avisos=avisos)
        await _publicar_y_commit(request, db, avisos)
    except BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    return {"success": True, "tarea": task.id, "numero": task.number, "estado": task.status}


@internal_router.post("/tareas/{task_id}/entregar")
async def entregar(
    task_id: str,
    payload: BoardResultInternal,
    request: Request,
    agent: Agent = Depends(agente_autenticado),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    avisos = Avisos()
    try:
        task = await _tarea_del_agente(db, agent, task_id)
        await _intento_vivo(db, request, agent, task)
        task = await board.deliver(db, task, payload.resultado, actor_agent=agent, avisos=avisos)
        await _publicar_y_commit(request, db, avisos)
    except BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    return {"success": True, "tarea": task.id, "numero": task.number, "estado": task.status}
