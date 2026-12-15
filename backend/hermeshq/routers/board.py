from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.core.security import ensure_agent_access, get_current_user, require_admin
from hermeshq.database import get_db_session
from hermeshq.models.agent import Agent
from hermeshq.models.board import BoardTask
from hermeshq.models.user import User
from hermeshq.schemas.board import (
    BoardAgentRead,
    BoardChannelCreate,
    BoardChannelRead,
    BoardChannelUpdate,
    BoardDependencyAdd,
    BoardMembers,
    BoardPostCreate,
    BoardPostRead,
    BoardTaskCreate,
    BoardTaskDetail,
    BoardTaskPage,
    BoardTaskRead,
    BoardTaskUpdate,
    BoardUserRead,
)
from hermeshq.services import board
from hermeshq.services.audit import extract_ip

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/board", tags=["board"])


def _http(exc: board.BoardError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"codigo": exc.codigo, "error": exc.mensaje})


def _emisor(request: Request) -> board.Emisor | None:
    return getattr(request.app.state, "board_emisor", None)


def board_assigner_wake() -> None:
    from hermeshq.services import board_assigner

    board_assigner.notify()


async def _sincronizar_agentes(request: Request, agentes: list[Agent]) -> None:
    manager = getattr(request.app.state, "installation_manager", None)
    if manager is None:
        return
    for agent in agentes:
        try:
            await manager.sync_agent_installation(agent)
        except Exception:  # noqa: BLE001
            logger.exception("No se pudo sincronizar la instalación del agente %s", agent.id)


async def _nombres(db: AsyncSession, agentes: set[str], usuarios: set[str]) -> tuple[dict[str, str], dict[str, str]]:
    nombres_agentes: dict[str, str] = {}
    nombres_usuarios: dict[str, str] = {}
    if agentes:
        filas = await db.execute(select(Agent.id, Agent.name).where(Agent.id.in_(agentes)))
        nombres_agentes = dict(filas.all())
    if usuarios:
        filas = await db.execute(select(User.id, User.display_name, User.username).where(User.id.in_(usuarios)))
        nombres_usuarios = {i: (display or usuario) for i, display, usuario in filas.all()}
    return nombres_agentes, nombres_usuarios


async def _channel_read(db: AsyncSession, canal: board.BoardChannel) -> BoardChannelRead:
    return BoardChannelRead(
        **{
            campo: getattr(canal, campo)
            for campo in (
                "id",
                "slug",
                "name",
                "description",
                "created_by_user_id",
                "next_number",
                "last_activity_at",
                "created_at",
                "updated_at",
            )
        },
        agent_ids=await board.channel_agent_ids(db, canal.id),
        user_ids=await board.channel_user_ids(db, canal.id),
        open_tasks=await board.open_task_count(db, canal.id),
    )


async def _numeros(db: AsyncSession, task: BoardTask) -> tuple[list[int], list[int]]:
    dependencias = await board.dependencies_of(db, task.id)
    return [d.number for d in dependencias], [d.number for d in dependencias if d.status != "done"]


async def _tasks_read(
    db: AsyncSession, tareas: list[BoardTask], nombres_agentes: dict[str, str]
) -> list[BoardTaskRead]:
    salidas = []
    for task in tareas:
        depende, espera = await _numeros(db, task)
        salidas.append(
            BoardTaskRead(
                id=task.id,
                channel_id=task.channel_id,
                number=task.number,
                title=task.title,
                body=task.body,
                status=task.status,
                priority=task.priority,
                labels=list(task.labels or []),
                created_by_user_id=task.created_by_user_id,
                created_by_agent_id=task.created_by_agent_id,
                assigned_agent_id=task.assigned_agent_id,
                assigned_agent_name=nombres_agentes.get(task.assigned_agent_id or ""),
                attempt_count=task.attempt_count,
                result=task.result,
                blocked_reason=task.blocked_reason,
                depends_on=depende,
                waiting_for=espera,
                queued_at=task.queued_at,
                last_activity_at=task.last_activity_at,
                completed_at=task.completed_at,
                created_at=task.created_at,
                updated_at=task.updated_at,
            )
        )
    return salidas


async def _tarea(db: AsyncSession, user: User, task_id: str) -> BoardTask:
    task = await board.get_task(db, task_id)
    if task is None:
        raise _http(board.BoardError("tarea_inexistente", "La tarea no existe", 404))
    await board.require_channel(db, user, task.channel_id)
    return task


async def _tarea_administrable(db: AsyncSession, user: User, task_id: str) -> BoardTask:
    task = await _tarea(db, user, task_id)
    if user.role != "admin" and task.created_by_user_id != user.id:
        raise _http(
            board.BoardError("sin_permiso", "Solo un administrador o quien creó la tarea puede hacer esto", 403)
        )
    return task


@router.get("/channels", response_model=list[BoardChannelRead])
async def list_channels(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> list[BoardChannelRead]:
    return [await _channel_read(db, canal) for canal in await board.visible_channels(db, user)]


@router.post("/channels", response_model=BoardChannelRead, status_code=status.HTTP_201_CREATED)
async def create_channel(
    payload: BoardChannelCreate,
    request: Request,
    user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> BoardChannelRead:
    avisos = board.Avisos()
    try:
        canal, cambiados = await board.create_channel(
            db,
            name=payload.name,
            description=payload.description,
            slug=payload.slug,
            agent_ids=payload.agent_ids,
            user_ids=payload.user_ids,
            actor=user,
            avisos=avisos,
            ip=extract_ip(request),
        )
        await db.commit()
    except board.BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await avisos.publicar(_emisor(request))
    await _sincronizar_agentes(request, cambiados)
    return await _channel_read(db, canal)


@router.get("/channels/{channel_id}", response_model=BoardChannelRead)
async def read_channel(
    channel_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BoardChannelRead:
    try:
        canal = await board.require_channel(db, user, channel_id)
    except board.BoardError as exc:
        raise _http(exc) from exc
    return await _channel_read(db, canal)


@router.patch("/channels/{channel_id}", response_model=BoardChannelRead)
async def update_channel(
    channel_id: str,
    payload: BoardChannelUpdate,
    request: Request,
    user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> BoardChannelRead:
    avisos = board.Avisos()
    try:
        canal = await board.get_channel(db, channel_id)
        if canal is None:
            raise board.BoardError("canal_inexistente", "El canal no existe", 404)
        canal = await board.update_channel(
            db,
            canal,
            name=payload.name,
            description=payload.description,
            slug=payload.slug,
            actor=user,
            avisos=avisos,
            ip=extract_ip(request),
        )
        await db.commit()
    except board.BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await avisos.publicar(_emisor(request))
    return await _channel_read(db, canal)


@router.delete("/channels/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_channel(
    channel_id: str,
    request: Request,
    user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> None:
    avisos = board.Avisos()
    try:
        canal = await board.get_channel(db, channel_id)
        if canal is None:
            raise board.BoardError("canal_inexistente", "El canal no existe", 404)
        cambiados = await board.delete_channel(db, canal, actor=user, avisos=avisos, ip=extract_ip(request))
        await db.commit()
    except board.BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await avisos.publicar(_emisor(request))
    await _sincronizar_agentes(request, cambiados)


@router.get("/channels/{channel_id}/agents", response_model=list[BoardAgentRead])
async def list_channel_agents(
    channel_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> list[BoardAgentRead]:
    try:
        await board.require_channel(db, user, channel_id)
    except board.BoardError as exc:
        raise _http(exc) from exc
    ids = await board.channel_agent_ids(db, channel_id)
    if not ids:
        return []
    filas = await db.execute(select(Agent).where(Agent.id.in_(ids)).order_by(Agent.name.asc()))
    return [BoardAgentRead.model_validate(a) for a in filas.scalars().all()]


@router.put("/channels/{channel_id}/agents", response_model=list[BoardAgentRead])
async def set_channel_agents(
    channel_id: str,
    payload: BoardMembers,
    request: Request,
    user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> list[BoardAgentRead]:
    avisos = board.Avisos()
    try:
        canal = await board.get_channel(db, channel_id)
        if canal is None:
            raise board.BoardError("canal_inexistente", "El canal no existe", 404)
        cambiados = await board.set_channel_agents(
            db, canal, payload.ids, actor=user, avisos=avisos, ip=extract_ip(request)
        )
        await db.commit()
    except board.BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await avisos.publicar(_emisor(request))
    await _sincronizar_agentes(request, cambiados)
    return await list_channel_agents(channel_id, user, db)


@router.get("/channels/{channel_id}/users", response_model=list[BoardUserRead])
async def list_channel_users(
    channel_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> list[BoardUserRead]:
    try:
        await board.require_channel(db, user, channel_id)
    except board.BoardError as exc:
        raise _http(exc) from exc
    ids = await board.channel_user_ids(db, channel_id)
    if not ids:
        return []
    filas = await db.execute(select(User).where(User.id.in_(ids)).order_by(User.username.asc()))
    return [BoardUserRead.model_validate(u) for u in filas.scalars().all()]


@router.put("/channels/{channel_id}/users", response_model=list[BoardUserRead])
async def set_channel_users(
    channel_id: str,
    payload: BoardMembers,
    request: Request,
    user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> list[BoardUserRead]:
    avisos = board.Avisos()
    try:
        canal = await board.get_channel(db, channel_id)
        if canal is None:
            raise board.BoardError("canal_inexistente", "El canal no existe", 404)
        await board.set_channel_users(db, canal, payload.ids, actor=user, avisos=avisos, ip=extract_ip(request))
        await db.commit()
    except board.BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await avisos.publicar(_emisor(request))
    return await list_channel_users(channel_id, user, db)


@router.get("/channels/{channel_id}/tasks", response_model=BoardTaskPage)
async def list_tasks(
    channel_id: str,
    estado: str | None = None,
    limit: int = 50,
    offset: int = 0,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BoardTaskPage:
    try:
        await board.require_channel(db, user, channel_id)
    except board.BoardError as exc:
        raise _http(exc) from exc
    condiciones = [BoardTask.channel_id == channel_id]
    if estado:
        condiciones.append(BoardTask.status == estado)
    total = await db.scalar(select(func.count()).select_from(BoardTask).where(*condiciones))
    filas = await db.execute(
        select(BoardTask)
        .where(*condiciones)
        .order_by(BoardTask.number.desc())
        .limit(max(1, min(limit, 200)))
        .offset(max(0, offset))
    )
    tareas = list(filas.scalars().all())
    nombres, _ = await _nombres(db, {t.assigned_agent_id for t in tareas if t.assigned_agent_id}, set())
    return BoardTaskPage(items=await _tasks_read(db, tareas, nombres), total=int(total or 0))


@router.post("/channels/{channel_id}/tasks", response_model=BoardTaskRead, status_code=status.HTTP_201_CREATED)
async def create_task(
    channel_id: str,
    payload: BoardTaskCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BoardTaskRead:
    avisos = board.Avisos()
    try:
        canal = await board.require_channel(db, user, channel_id)
        task = await board.create_task(
            db,
            canal,
            title=payload.title,
            body=payload.body,
            priority=payload.priority,
            labels=payload.labels,
            depends_on=payload.depends_on,
            creator_user=user,
            avisos=avisos,
            ip=extract_ip(request),
        )
        if payload.agent_id:
            from hermeshq.services import board_assigner

            await ensure_agent_access(db, user, payload.agent_id)
            await db.execute(select(Agent.id).where(Agent.id == payload.agent_id).with_for_update())
            pool = await board_assigner.candidates(db, canal.id)
            selected = next((a for a, _ in pool if a.id == payload.agent_id), None)
            if not selected or task.status != "ready" or await board.unsatisfied_dependencies(db, task):
                raise HTTPException(status_code=409, detail="Agent or task is not ready for assignment")
            await board_assigner.assign(db, task, selected, avisos)
        await db.commit()
    except board.BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await avisos.publicar(_emisor(request))
    board_assigner_wake()
    if payload.agent_id:
        request.app.state.supervisor.wake_dispatcher()
    return (await _tasks_read(db, [task], {}))[0]


@router.get("/tasks/{task_id}", response_model=BoardTaskDetail)
async def read_task(
    task_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BoardTaskDetail:
    try:
        task = await _tarea(db, user, task_id)
    except board.BoardError as exc:
        raise _http(exc) from exc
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


@router.patch("/tasks/{task_id}", response_model=BoardTaskRead)
async def update_task(
    task_id: str,
    payload: BoardTaskUpdate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BoardTaskRead:
    avisos = board.Avisos()
    try:
        task = await _tarea_administrable(db, user, task_id)
        task = await board.update_task(
            db,
            task,
            title=payload.title,
            body=payload.body,
            priority=payload.priority,
            labels=payload.labels,
            actor=user,
            avisos=avisos,
            ip=extract_ip(request),
        )
        await db.commit()
    except board.BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await avisos.publicar(_emisor(request))
    return (await _tasks_read(db, [task], {}))[0]


@router.post("/tasks/{task_id}/posts", response_model=BoardPostRead, status_code=status.HTTP_201_CREATED)
async def create_post(
    task_id: str,
    payload: BoardPostCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BoardPostRead:
    avisos = board.Avisos()
    try:
        task = await _tarea(db, user, task_id)
        if task.status in ("cancelled", "done", "failed"):
            raise board.BoardError("estado_invalido", "La tarea ya terminó; no admite comentarios", 409)
        post = await board.add_post(
            db, task, kind="update", body=payload.body, author_user=user, avisos=avisos, ip=extract_ip(request)
        )
        await db.commit()
    except board.BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await avisos.publicar(_emisor(request))
    return BoardPostRead(
        id=post.id,
        board_task_id=post.board_task_id,
        author_type=post.author_type,
        author_user_id=post.author_user_id,
        author_agent_id=post.author_agent_id,
        author_name=user.display_name or user.username,
        kind=post.kind,
        body=post.body,
        created_at=post.created_at,
    )


@router.post("/tasks/{task_id}/dependencies", response_model=BoardTaskRead, status_code=status.HTTP_201_CREATED)
async def add_dependency(
    task_id: str,
    payload: BoardDependencyAdd,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BoardTaskRead:
    avisos = board.Avisos()
    try:
        task = await _tarea_administrable(db, user, task_id)
        task = await board.add_dependency(
            db, task, payload.depends_on_id, actor=user, avisos=avisos, ip=extract_ip(request)
        )
        await db.commit()
    except board.BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await avisos.publicar(_emisor(request))
    return (await _tasks_read(db, [task], {}))[0]


@router.delete("/tasks/{task_id}/dependencies/{depends_on_id}", response_model=BoardTaskRead)
async def remove_dependency(
    task_id: str,
    depends_on_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BoardTaskRead:
    avisos = board.Avisos()
    try:
        task = await _tarea_administrable(db, user, task_id)
        await board.remove_dependency(db, task, depends_on_id, actor=user, avisos=avisos, ip=extract_ip(request))
        await db.commit()
    except board.BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await avisos.publicar(_emisor(request))
    return (await _tasks_read(db, [task], {}))[0]


@router.post("/tasks/{task_id}/unblock", response_model=BoardTaskRead)
async def unblock_task(
    task_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BoardTaskRead:
    avisos = board.Avisos()
    try:
        task = await _tarea(db, user, task_id)
        task = await board.unblock(db, task, actor=user, avisos=avisos, ip=extract_ip(request))
        await db.commit()
    except board.BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await avisos.publicar(_emisor(request))
    board_assigner_wake()
    return (await _tasks_read(db, [task], {}))[0]


@router.post("/tasks/{task_id}/cancel", response_model=BoardTaskRead)
async def cancel_task(
    task_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BoardTaskRead:
    avisos = board.Avisos()
    ejecucion: str | None = None
    try:
        task = await _tarea_administrable(db, user, task_id)
        ejecucion = await board.cancel(db, task, actor=user, avisos=avisos, ip=extract_ip(request))
        await db.commit()
    except board.BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await avisos.publicar(_emisor(request))
    if ejecucion:
        supervisor = getattr(request.app.state, "supervisor", None)
        if supervisor is not None:
            await supervisor.cancel_task(ejecucion)
    return (await _tasks_read(db, [task], {}))[0]


@router.post("/tasks/{task_id}/requeue", response_model=BoardTaskRead)
async def requeue_task(
    task_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BoardTaskRead:
    avisos = board.Avisos()
    try:
        task = await _tarea_administrable(db, user, task_id)
        task = await board.requeue(db, task, actor=user, avisos=avisos, ip=extract_ip(request))
        await db.commit()
    except board.BoardError as exc:
        await db.rollback()
        raise _http(exc) from exc
    await avisos.publicar(_emisor(request))
    board_assigner_wake()
    return (await _tasks_read(db, [task], {}))[0]
