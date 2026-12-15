from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from hermeshq.core.events import EventAudience, EventBroker
from hermeshq.models.agent import Agent
from hermeshq.models.base import utcnow
from hermeshq.models.board import BoardChannelAgent, BoardTask, BoardTaskDep
from hermeshq.models.task import Task
from hermeshq.models.user import User
from hermeshq.services import board
from hermeshq.services.board import ACTIVA, FALLIDAS, VIVAS_EJECUCION, Avisos, Emisor, auditar, system_post
from hermeshq.services.task_board import next_board_order, runtime_status_to_board_column

logger = logging.getLogger(__name__)


def notify() -> None:
    actual = _actual
    if actual is not None:
        actual.wake()


def creador_de_emisor(broker: EventBroker | None, session_factory: async_sessionmaker[AsyncSession]) -> Emisor:
    async def emitir(channel_id: str, task_id: str | None) -> None:
        if broker is None:
            return
        async with session_factory() as session:
            agent_ids = frozenset(await board.channel_agent_ids(session, channel_id))
            admin_ids = await session.scalars(select(User.id).where(User.role == "admin"))
            user_ids = frozenset(admin_ids.all()) | frozenset(await board.channel_user_ids(session, channel_id))
        if not agent_ids and not user_ids:
            return
        await broker.publish(
            {"type": board.BOARD_EVENT_TYPE, "channel_id": channel_id, "task_id": task_id},
            audience=EventAudience(agent_ids=agent_ids, user_ids=user_ids),
        )

    return emitir


async def assignables(db: AsyncSession, limit: int) -> list[str]:
    dep = aliased(BoardTask)
    result = await db.execute(
        select(BoardTask.id)
        .outerjoin(BoardTaskDep, BoardTaskDep.task_id == BoardTask.id)
        .outerjoin(dep, dep.id == BoardTaskDep.depends_on_task_id)
        .where(BoardTask.status == "ready")
        .group_by(BoardTask.id)
        .having(func.count(dep.id).filter(dep.status != "done") == 0)
        .order_by(BoardTask.priority.asc(), BoardTask.queued_at.asc(), BoardTask.id.asc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def candidates(db: AsyncSession, channel_id: str) -> list[tuple[Agent, int]]:
    ocupados = select(BoardTask.assigned_agent_id).where(
        BoardTask.status.in_(ACTIVA), BoardTask.assigned_agent_id.is_not(None)
    )
    pendientes = (
        select(Task.agent_id, func.count().label("total"))
        .where(Task.status.in_(VIVAS_EJECUCION))
        .group_by(Task.agent_id)
        .subquery()
    )
    result = await db.execute(
        select(Agent, func.coalesce(pendientes.c.total, 0))
        .join(BoardChannelAgent, BoardChannelAgent.agent_id == Agent.id)
        .outerjoin(pendientes, pendientes.c.agent_id == Agent.id)
        .where(
            BoardChannelAgent.channel_id == channel_id,
            Agent.status == "running",
            Agent.is_archived.is_(False),
            Agent.id.not_in(ocupados),
        )
        .order_by(func.coalesce(pendientes.c.total, 0).asc(), Agent.name.asc())
    )
    return [(agent, int(total)) for agent, total in result.all()]


async def assign(db: AsyncSession, task: BoardTask, agent: Agent, avisos: Avisos | None = None) -> Task:
    canal = await board.get_channel(db, task.channel_id)
    if canal is None:
        raise board.BoardError("canal_inexistente", "El canal no existe", 404)
    dependencias = [(d, d.result or "") for d in await board.dependencies_of(db, task.id) if d.status == "done"]
    ejecucion = Task(
        agent_id=agent.id,
        source_agent_id=task.created_by_agent_id,
        created_by_user_id=task.created_by_user_id,
        priority=task.priority,
        title=f"[Tablero #{task.number}] {task.title}"[:512],
        prompt=board.build_prompt(task, canal, dependencias, await board.posts_of(db, task.id)),
        metadata_json={"board_task_id": task.id, "title": task.title},
    )
    ejecucion.board_column = runtime_status_to_board_column(ejecucion.status)
    ejecucion.board_order = next_board_order()
    ejecucion.board_manual = False
    db.add(ejecucion)
    await db.flush()
    task.status = "assigned"
    task.assigned_agent_id = agent.id
    task.last_execution_task_id = ejecucion.id
    task.attempt_count += 1
    task.blocked_reason = None
    await db.flush()
    task.last_activity_at = utcnow()
    canal.last_activity_at = task.last_activity_at
    await system_post(db, task, f"Asignada a {agent.name} (intento {task.attempt_count}).")
    await auditar(
        db,
        "board.task.assign",
        "board_task",
        task.id,
        target_name=task.title,
        details={"agent_id": agent.id, "execution_task_id": ejecucion.id, "attempt": task.attempt_count},
    )
    if avisos is not None:
        avisos.avisar(task.channel_id, task.id)
    return ejecucion


async def assign_ready(db: AsyncSession, max_per_tick: int, avisos: Avisos | None = None) -> bool:
    ids = await assignables(db, max_per_tick)
    if not ids:
        return False
    creadas = False
    tareas = (
        (
            await db.execute(
                select(BoardTask).where(BoardTask.id.in_(ids)).with_for_update(skip_locked=True, key_share=True)
            )
        )
        .scalars()
        .all()
    )
    for task in tareas:
        if task.status != "ready":
            continue
        if await board.unsatisfied_dependencies(db, task):
            continue
        pool = await candidates(db, task.channel_id)
        if not pool:
            continue
        for agent, _ in pool:
            locked = await db.scalar(select(Agent.id).where(Agent.id == agent.id).with_for_update(skip_locked=True))
            if locked and any(a.id == locked for a, _ in await candidates(db, task.channel_id)):
                await assign(db, task, agent, avisos)
                creadas = True
                break
    return creadas


async def _reencolar(db: AsyncSession, task: BoardTask, mensaje: str) -> None:
    task.status = "ready"
    task.assigned_agent_id = None
    task.blocked_reason = None
    await db.flush()
    await system_post(db, task, mensaje)


async def _completar(db: AsyncSession, task: BoardTask, respuesta: str) -> None:
    agent = await db.get(Agent, task.assigned_agent_id) if task.assigned_agent_id else None
    texto = respuesta.strip()
    if not await board.has_result(db, task):
        await board.add_post(db, task, kind="result", body=texto or "(sin respuesta)", author_agent=agent, avisos=None)
    task.result = task.result or (texto or None)
    task.blocked_reason = None
    task.status = "done"
    task.completed_at = utcnow()
    await db.flush()
    await auditar(db, "board.task.complete", "board_task", task.id, target_name=task.title, actor=agent)


async def _reflejar_ejecucion(
    db: AsyncSession,
    task: BoardTask,
    ejecucion: Task | None,
    *,
    max_attempts: int,
) -> bool:
    if ejecucion is None:
        await _reencolar(db, task, "La ejecución asociada ya no existe; la tarea vuelve a la lista.")
        return True
    estado = ejecucion.status
    if estado in ("pending", "queued"):
        if task.status != "assigned":
            task.status = "assigned"
            await db.flush()
            return True
        return False
    if estado == "running":
        if task.status != "in_progress":
            task.status = "in_progress"
            await db.flush()
            return True
        return False
    if estado == "completed":
        await _completar(db, task, ejecucion.response or "")
        return True
    if estado == "failed":
        error = (ejecucion.error_message or "Error sin detalle").strip()
        intento = task.attempt_count
        if intento >= max_attempts:
            task.status = "failed"
            task.completed_at = utcnow()
            await db.flush()
            await system_post(db, task, f"Falló definitivamente tras {intento} intentos. Último error: {error}")
        else:
            await _reencolar(db, task, f"Falló el intento {intento}; vuelve a la lista. Error: {error}")
        await auditar(
            db,
            "board.task.fail",
            "board_task",
            task.id,
            target_name=task.title,
            details={"attempts": intento, "retried": intento < max_attempts, "error": error[:500]},
        )
        return True
    if estado == "cancelled":
        task.status = "cancelled"
        task.blocked_reason = None
        task.completed_at = utcnow()
        await db.flush()
        await system_post(db, task, "Cancelada.")
        await auditar(db, "board.task.cancel", "board_task", task.id, target_name=task.title, details={"by": "runtime"})
        return True
    return False


async def _bloquear_por_dependencias(db: AsyncSession, avisos: Avisos | None) -> bool:
    dep = aliased(BoardTask)
    result = await db.execute(
        select(BoardTask.id)
        .join(BoardTaskDep, BoardTaskDep.task_id == BoardTask.id)
        .join(dep, dep.id == BoardTaskDep.depends_on_task_id)
        .where(BoardTask.status == "ready", dep.status.in_(FALLIDAS))
        .distinct()
    )
    cambiado = False
    for task_id in result.scalars().all():
        task = await board.get_task(db, task_id)
        if task is not None and await board.block_if_failed_dependency(db, task):
            if avisos is not None:
                avisos.avisar(task.channel_id, task.id)
            cambiado = True
    return cambiado


async def reconcile(db: AsyncSession, avisos: Avisos | None = None, *, max_attempts: int = 3) -> bool:
    cambiado = False
    vivas = (await db.execute(select(BoardTask).where(BoardTask.status.in_(ACTIVA)))).scalars().all()
    for task in vivas:
        ejecucion = await db.get(Task, task.last_execution_task_id) if task.last_execution_task_id else None
        if await _reflejar_ejecucion(db, task, ejecucion, max_attempts=max_attempts):
            if avisos is not None:
                avisos.avisar(task.channel_id, task.id)
            cambiado = True
    if await _bloquear_por_dependencias(db, avisos):
        cambiado = True
    return cambiado


class BoardAssigner:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        emisor: Emisor | None,
        *,
        interval_seconds: float,
        max_attempts: int,
        max_per_tick: int,
        on_tasks_created: Callable[[], None] | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.emisor = emisor
        self.interval_seconds = interval_seconds
        self.max_attempts = max_attempts
        self.max_per_tick = max_per_tick
        self.on_tasks_created = on_tasks_created
        self._wakeup = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._stopping = False

    def wake(self) -> None:
        self._wakeup.set()

    def start(self) -> None:
        global _actual
        if self._task is not None:
            return
        _actual = self
        self._stopping = False
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def stop(self) -> None:
        global _actual
        self._stopping = True
        self.wake()
        task, self._task = self._task, None
        if _actual is self:
            _actual = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def tick(self) -> bool:
        avisos = Avisos()
        try:
            async with self.session_factory() as session:
                try:
                    await reconcile(session, avisos, max_attempts=self.max_attempts)
                    creadas = await assign_ready(session, self.max_per_tick, avisos)
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise
        finally:
            await avisos.publicar(self.emisor)
        return creadas

    async def _run(self) -> None:
        while not self._stopping:
            self._wakeup.clear()
            try:
                if await self.tick() and self.on_tasks_created is not None:
                    self.on_tasks_created()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("El asignador del tablero falló en este ciclo")
            try:
                await asyncio.wait_for(self._wakeup.wait(), timeout=self.interval_seconds)
            except TimeoutError:
                pass


_actual: BoardAssigner | None = None


class Despertador(Protocol):
    def wake_dispatcher(self) -> None: ...


def crear_asignador(
    session_factory: async_sessionmaker[AsyncSession],
    emisor: Emisor | None,
    supervisor: Despertador,
    *,
    interval_seconds: float,
    max_attempts: int,
    max_per_tick: int,
) -> BoardAssigner:
    return BoardAssigner(
        session_factory,
        emisor,
        interval_seconds=interval_seconds,
        max_attempts=max_attempts,
        max_per_tick=max_per_tick,
        on_tasks_created=supervisor.wake_dispatcher,
    )
