from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Awaitable, Callable

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.models.agent import Agent
from hermeshq.models.base import utcnow
from hermeshq.models.board import (
    BOARD_TERMINAL_STATUSES,
    BoardChannel,
    BoardChannelAgent,
    BoardChannelUser,
    BoardPost,
    BoardTask,
    BoardTaskDep,
)
from hermeshq.models.task import Task
from hermeshq.models.user import User
from hermeshq.services.audit import record_audit

logger = logging.getLogger(__name__)

BOARD_TOOLSET = "hermeshq_board"
BOARD_EVENT_TYPE = "board.updated"
ACTIVA = ("assigned", "in_progress")
VIVAS_EJECUCION = ("pending", "queued", "running")
FALLIDAS = ("failed", "cancelled")

Emisor = Callable[[str, "str | None"], Awaitable[None]]
Actor = User | Agent | None


class BoardError(Exception):
    def __init__(self, codigo: str, mensaje: str, status: int = 400) -> None:
        super().__init__(mensaje)
        self.codigo = codigo
        self.mensaje = mensaje
        self.status = status


class Avisos:
    def __init__(self) -> None:
        self.pendientes: list[tuple[str, str | None]] = []

    def avisar(self, channel_id: str, task_id: str | None = None) -> None:
        self.pendientes.append((channel_id, task_id))

    async def publicar(self, emisor: Emisor | None) -> None:
        pendientes, self.pendientes = self.pendientes, []
        if emisor is None:
            return
        for channel_id, task_id in pendientes:
            try:
                await emisor(channel_id, task_id)
            except Exception:  # noqa: BLE001
                logger.exception("No se pudo publicar el evento del tablero del canal %s", channel_id)


def _touch(task: BoardTask, channel: BoardChannel | None = None) -> None:
    momento = utcnow()
    task.last_activity_at = momento
    if channel is not None:
        channel.last_activity_at = momento


async def auditar(
    db: AsyncSession,
    action: str,
    target_type: str,
    target_id: str | None,
    *,
    target_name: str | None = None,
    actor: Actor = None,
    ip: str | None = None,
    details: dict | None = None,
) -> None:
    detalle = dict(details or {})
    if isinstance(actor, User):
        campos = {"actor_id": actor.id, "actor_username": actor.username, "actor_role": actor.role}
    elif isinstance(actor, Agent):
        campos = {"actor_id": None, "actor_username": actor.name, "actor_role": "agent"}
        detalle["agent_id"] = actor.id
    else:
        campos = {}
    await record_audit(
        db,
        action=action,
        target_type=target_type,
        target_id=target_id,
        target_name=target_name,
        ip_address=ip,
        details=detalle or None,
        **campos,
    )


def _asegurar_toolset(agent: Agent, querido: bool) -> bool:
    toolsets = list(agent.enabled_toolsets or [])
    tiene = BOARD_TOOLSET in toolsets
    if querido and not tiene:
        agent.enabled_toolsets = [*toolsets, BOARD_TOOLSET]
        return True
    if not querido and tiene:
        agent.enabled_toolsets = [t for t in toolsets if t != BOARD_TOOLSET]
        return True
    return False


def _normalizar_slug(valor: str) -> str:
    texto = unicodedata.normalize("NFKD", valor).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", texto.lower()).strip("-")[:64]


def _slug_valido(valor: str) -> bool:
    return len(valor) <= 64 and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", valor) is not None


async def get_channel(db: AsyncSession, channel_id: str) -> BoardChannel | None:
    return await db.get(BoardChannel, channel_id)


async def get_channel_by_slug(db: AsyncSession, slug: str) -> BoardChannel | None:
    texto = (slug or "").strip().lower()
    if not texto:
        return None
    return await db.scalar(select(BoardChannel).where(BoardChannel.slug == texto))


async def get_task(db: AsyncSession, task_id: str) -> BoardTask | None:
    return await db.get(BoardTask, task_id)


async def channel_agent_ids(db: AsyncSession, channel_id: str) -> list[str]:
    result = await db.execute(
        select(BoardChannelAgent.agent_id)
        .where(BoardChannelAgent.channel_id == channel_id)
        .order_by(BoardChannelAgent.agent_id)
    )
    return list(result.scalars().all())


async def channel_user_ids(db: AsyncSession, channel_id: str) -> list[str]:
    result = await db.execute(
        select(BoardChannelUser.user_id)
        .where(BoardChannelUser.channel_id == channel_id)
        .order_by(BoardChannelUser.user_id)
    )
    return list(result.scalars().all())


async def agent_channel_ids(db: AsyncSession, agent_id: str) -> set[str]:
    result = await db.execute(select(BoardChannelAgent.channel_id).where(BoardChannelAgent.agent_id == agent_id))
    return set(result.scalars().all())


async def user_can_access(db: AsyncSession, user: User, channel_id: str) -> bool:
    if user.role == "admin":
        return True
    vinculo = await db.scalar(
        select(BoardChannelUser.user_id).where(
            BoardChannelUser.channel_id == channel_id, BoardChannelUser.user_id == user.id
        )
    )
    return vinculo is not None


async def require_channel(db: AsyncSession, user: User, channel_id: str) -> BoardChannel:
    canal = await get_channel(db, channel_id)
    if canal is None or not await user_can_access(db, user, channel_id):
        raise BoardError("canal_inexistente", "El canal no existe o no tienes acceso", 404)
    return canal


async def require_task_in_channel(db: AsyncSession, task_id: str, channel_id: str) -> BoardTask:
    task = await get_task(db, task_id)
    if task is None or task.channel_id != channel_id:
        raise BoardError("tarea_inexistente", "La tarea no existe en este canal", 404)
    return task


async def visible_channels(db: AsyncSession, user: User) -> list[BoardChannel]:
    if user.role == "admin":
        result = await db.execute(select(BoardChannel).order_by(BoardChannel.name.asc()))
    else:
        result = await db.execute(
            select(BoardChannel)
            .join(BoardChannelUser, BoardChannelUser.channel_id == BoardChannel.id)
            .where(BoardChannelUser.user_id == user.id)
            .order_by(BoardChannel.name.asc())
        )
    return list(result.scalars().all())


async def agent_channels(db: AsyncSession, agent_id: str) -> list[BoardChannel]:
    result = await db.execute(
        select(BoardChannel)
        .join(BoardChannelAgent, BoardChannelAgent.channel_id == BoardChannel.id)
        .where(BoardChannelAgent.agent_id == agent_id)
        .order_by(BoardChannel.name.asc())
    )
    return list(result.scalars().all())


async def require_agent_member(db: AsyncSession, agent_id: str, channel_id: str) -> BoardChannel:
    canal = await get_channel(db, channel_id)
    if canal is None:
        raise BoardError("canal_inexistente", "El canal no existe", 404)
    if agent_id not in await channel_agent_ids(db, channel_id):
        raise BoardError("no_miembro", "El agente no es miembro del canal", 403)
    return canal


async def open_task_count(db: AsyncSession, channel_id: str) -> int:
    total = await db.scalar(
        select(func.count())
        .select_from(BoardTask)
        .where(BoardTask.channel_id == channel_id, BoardTask.status.not_in(BOARD_TERMINAL_STATUSES))
    )
    return int(total or 0)


async def _validar_agentes(db: AsyncSession, agent_ids: list[str]) -> dict[str, Agent]:
    ids = list(dict.fromkeys(str(a).strip() for a in agent_ids if a and str(a).strip()))
    if not ids:
        return {}
    result = await db.execute(select(Agent).where(Agent.id.in_(ids)))
    hallados = {a.id: a for a in result.scalars().all()}
    if any(i not in hallados or hallados[i].is_archived for i in ids):
        raise BoardError("agente_invalido", "Algún agente no existe o está archivado", 422)
    return {i: hallados[i] for i in ids}


async def _validar_usuarios(db: AsyncSession, user_ids: list[str]) -> list[str]:
    ids = list(dict.fromkeys(str(u).strip() for u in user_ids if u and str(u).strip()))
    if not ids:
        return []
    result = await db.execute(select(User.id).where(User.id.in_(ids)))
    hallados = set(result.scalars().all())
    if any(i not in hallados for i in ids):
        raise BoardError("usuario_invalido", "Algún usuario no existe", 422)
    return ids


async def create_channel(
    db: AsyncSession,
    *,
    name: str,
    description: str | None = None,
    slug: str | None = None,
    agent_ids: list[str] | None = None,
    user_ids: list[str] | None = None,
    actor: Actor = None,
    avisos: Avisos | None = None,
    ip: str | None = None,
) -> tuple[BoardChannel, list[Agent]]:
    nombre = name.strip()
    if not nombre:
        raise BoardError("nombre_invalido", "El canal necesita un nombre", 422)
    slug_final = (slug or "").strip().lower() or _normalizar_slug(nombre)
    if not _slug_valido(slug_final):
        raise BoardError("slug_invalido", "El identificador solo admite minúsculas, números y guiones", 422)
    if await get_channel_by_slug(db, slug_final) is not None:
        raise BoardError("slug_en_uso", "Ya existe un canal con ese identificador", 409)
    agentes = await _validar_agentes(db, agent_ids or [])
    usuarios = await _validar_usuarios(db, user_ids or [])
    canal = BoardChannel(
        slug=slug_final,
        name=nombre,
        description=(description or "").strip() or None,
        created_by_user_id=actor.id if isinstance(actor, User) else None,
        next_number=1,
    )
    db.add(canal)
    await db.flush()
    for agent_id in agentes:
        db.add(BoardChannelAgent(channel_id=canal.id, agent_id=agent_id))
    for user_id in usuarios:
        db.add(BoardChannelUser(channel_id=canal.id, user_id=user_id))
    cambiados = [a for a in agentes.values() if _asegurar_toolset(a, True)]
    await db.flush()
    await auditar(
        db,
        "board.channel.create",
        "board_channel",
        canal.id,
        target_name=canal.name,
        actor=actor,
        ip=ip,
        details={"agent_ids": list(agentes), "user_ids": usuarios},
    )
    if avisos is not None:
        avisos.avisar(canal.id)
    return canal, cambiados


async def update_channel(
    db: AsyncSession,
    canal: BoardChannel,
    *,
    name: str | None = None,
    description: str | None = None,
    slug: str | None = None,
    actor: Actor = None,
    avisos: Avisos | None = None,
    ip: str | None = None,
) -> BoardChannel:
    if name is not None:
        if not name.strip():
            raise BoardError("nombre_invalido", "El canal necesita un nombre", 422)
        canal.name = name.strip()
    if description is not None:
        canal.description = description.strip() or None
    if slug is not None:
        nuevo = slug.strip().lower()
        if not _slug_valido(nuevo):
            raise BoardError("slug_invalido", "El identificador solo admite minúsculas, números y guiones", 422)
        otro = await get_channel_by_slug(db, nuevo)
        if otro is not None and otro.id != canal.id:
            raise BoardError("slug_en_uso", "Ya existe un canal con ese identificador", 409)
        canal.slug = nuevo
    await db.flush()
    await auditar(db, "board.channel.update", "board_channel", canal.id, target_name=canal.name, actor=actor, ip=ip)
    if avisos is not None:
        avisos.avisar(canal.id)
    return canal


async def set_channel_agents(
    db: AsyncSession,
    canal: BoardChannel,
    agent_ids: list[str],
    *,
    actor: Actor = None,
    avisos: Avisos | None = None,
    ip: str | None = None,
) -> list[Agent]:
    agentes = await _validar_agentes(db, agent_ids)
    actuales = set(await channel_agent_ids(db, canal.id))
    for agent_id in actuales - set(agentes):
        await db.execute(
            delete(BoardChannelAgent).where(
                BoardChannelAgent.channel_id == canal.id, BoardChannelAgent.agent_id == agent_id
            )
        )
    for agent_id in agentes:
        if agent_id not in actuales:
            db.add(BoardChannelAgent(channel_id=canal.id, agent_id=agent_id))
    await db.flush()
    cambiados: list[Agent] = []
    for agent_id in sorted(actuales | set(agentes)):
        agent = agentes.get(agent_id) or await db.get(Agent, agent_id)
        if agent is None:
            continue
        miembro = agent_id in agentes or bool(await agent_channel_ids(db, agent_id))
        if _asegurar_toolset(agent, miembro):
            cambiados.append(agent)
    await db.flush()
    await auditar(
        db,
        "board.channel.agents",
        "board_channel",
        canal.id,
        target_name=canal.name,
        actor=actor,
        ip=ip,
        details={"agent_ids": list(agentes)},
    )
    if avisos is not None:
        avisos.avisar(canal.id)
    return cambiados


async def set_channel_users(
    db: AsyncSession,
    canal: BoardChannel,
    user_ids: list[str],
    *,
    actor: Actor = None,
    avisos: Avisos | None = None,
    ip: str | None = None,
) -> None:
    usuarios = await _validar_usuarios(db, user_ids)
    actuales = set(await channel_user_ids(db, canal.id))
    for user_id in actuales - set(usuarios):
        await db.execute(
            delete(BoardChannelUser).where(BoardChannelUser.channel_id == canal.id, BoardChannelUser.user_id == user_id)
        )
    for user_id in usuarios:
        if user_id not in actuales:
            db.add(BoardChannelUser(channel_id=canal.id, user_id=user_id))
    await db.flush()
    await auditar(
        db,
        "board.channel.users",
        "board_channel",
        canal.id,
        target_name=canal.name,
        actor=actor,
        ip=ip,
        details={"user_ids": usuarios},
    )
    if avisos is not None:
        avisos.avisar(canal.id)


async def delete_channel(
    db: AsyncSession,
    canal: BoardChannel,
    *,
    actor: Actor = None,
    avisos: Avisos | None = None,
    ip: str | None = None,
) -> list[Agent]:
    vivas = await open_task_count(db, canal.id)
    if vivas:
        raise BoardError(
            "canal_con_tareas_vivas",
            "El canal tiene tareas sin terminar: cáncelalas o espera a que terminen antes de borrarlo",
            409,
        )
    miembros = await channel_agent_ids(db, canal.id)
    await auditar(db, "board.channel.delete", "board_channel", canal.id, target_name=canal.name, actor=actor, ip=ip)
    canal_id = canal.id
    await db.delete(canal)
    await db.flush()
    cambiados: list[Agent] = []
    for agent_id in miembros:
        agent = await db.get(Agent, agent_id)
        if agent is not None and not (await agent_channel_ids(db, agent_id)) and _asegurar_toolset(agent, False):
            cambiados.append(agent)
    await db.flush()
    if avisos is not None:
        avisos.avisar(canal_id)
    return cambiados


async def posts_of(db: AsyncSession, task_id: str) -> list[BoardPost]:
    result = await db.execute(
        select(BoardPost)
        .where(BoardPost.board_task_id == task_id)
        .order_by(BoardPost.created_at.asc(), BoardPost.id.asc())
    )
    return list(result.scalars().all())


async def dependencies_of(db: AsyncSession, task_id: str) -> list[BoardTask]:
    result = await db.execute(
        select(BoardTask)
        .join(BoardTaskDep, BoardTaskDep.depends_on_task_id == BoardTask.id)
        .where(BoardTaskDep.task_id == task_id)
        .order_by(BoardTask.number.asc())
    )
    return list(result.scalars().all())


async def dependents_of(db: AsyncSession, task_id: str) -> list[BoardTask]:
    result = await db.execute(
        select(BoardTask)
        .join(BoardTaskDep, BoardTaskDep.task_id == BoardTask.id)
        .where(BoardTaskDep.depends_on_task_id == task_id)
        .order_by(BoardTask.number.asc())
    )
    return list(result.scalars().all())


async def unsatisfied_dependencies(db: AsyncSession, task: BoardTask) -> list[BoardTask]:
    return [d for d in await dependencies_of(db, task.id) if d.status != "done"]


async def _crea_ciclo(db: AsyncSession, task_id: str, depende_de: str) -> bool:
    pendientes = [depende_de]
    vistos: set[str] = set()
    while pendientes:
        actual = pendientes.pop()
        if actual == task_id:
            return True
        if actual in vistos:
            continue
        vistos.add(actual)
        pendientes.extend(d.id for d in await dependencies_of(db, actual))
    return False


async def has_result(db: AsyncSession, task: BoardTask) -> bool:
    return (
        await db.scalar(
            select(BoardPost.id).where(BoardPost.board_task_id == task.id, BoardPost.kind == "result").limit(1)
        )
        is not None
    )


async def add_post(
    db: AsyncSession,
    task: BoardTask,
    *,
    kind: str,
    body: str,
    author_user: User | None = None,
    author_agent: Agent | None = None,
    avisos: Avisos | None = None,
    ip: str | None = None,
    auditar_post: bool = True,
) -> BoardPost:
    texto = (body or "").strip()
    if not texto:
        raise BoardError("mensaje_vacio", "El mensaje no puede estar vacío", 422)
    autor_tipo = "user" if author_user is not None else ("agent" if author_agent is not None else "system")
    post = BoardPost(
        board_task_id=task.id,
        author_type=autor_tipo,
        author_user_id=author_user.id if author_user is not None else None,
        author_agent_id=author_agent.id if author_agent is not None else None,
        kind=kind,
        body=texto,
    )
    db.add(post)
    await db.flush()
    _touch(task)
    if autor_tipo != "system" and auditar_post:
        await auditar(
            db,
            "board.post.create",
            "board_task",
            task.id,
            target_name=task.title,
            actor=author_user or author_agent,
            ip=ip,
            details={"kind": kind},
        )
    if avisos is not None:
        avisos.avisar(task.channel_id, task.id)
    return post


async def system_post(db: AsyncSession, task: BoardTask, body: str) -> BoardPost:
    return await add_post(db, task, kind="system", body=body)


async def _failed_dependencies(db: AsyncSession, task: BoardTask) -> list[BoardTask]:
    return [d for d in await unsatisfied_dependencies(db, task) if d.status in FALLIDAS]


def _motivo_dependencias(fallidas: list[BoardTask]) -> str:
    partes = [f"#{d.number} «{d.title}» ({'fallida' if d.status == 'failed' else 'cancelada'})" for d in fallidas]
    return "Dependencia sin completar: " + "; ".join(partes)


async def block_if_failed_dependency(db: AsyncSession, task: BoardTask) -> bool:
    fallidas = await _failed_dependencies(db, task)
    if not fallidas or task.status in BOARD_TERMINAL_STATUSES or task.status == "assigned":
        return False
    motivo = _motivo_dependencias(fallidas)
    if task.status == "blocked" and task.blocked_reason == motivo:
        return False
    task.status = "blocked"
    task.blocked_reason = motivo
    await db.flush()
    await system_post(db, task, motivo)
    return True


async def _dependencia(db: AsyncSession, canal: BoardChannel, referencia: str) -> BoardTask | None:
    numero = referencia.lstrip("#")
    if numero.isdigit():
        return await db.scalar(
            select(BoardTask).where(BoardTask.channel_id == canal.id, BoardTask.number == int(numero))
        )
    return await get_task(db, referencia)


async def create_task(
    db: AsyncSession,
    canal: BoardChannel,
    *,
    title: str,
    body: str | None = None,
    priority: int = 5,
    labels: list[str] | None = None,
    depends_on: list[str] | None = None,
    creator_user: User | None = None,
    creator_agent: Agent | None = None,
    avisos: Avisos | None = None,
    ip: str | None = None,
) -> BoardTask:
    titulo = title.strip()
    if not titulo:
        raise BoardError("titulo_invalido", "La tarea necesita un título", 422)
    objetivos = []
    for referencia in dict.fromkeys(str(d).strip() for d in depends_on or [] if str(d).strip()):
        objetivo = await _dependencia(db, canal, referencia)
        if objetivo is None or objetivo.channel_id != canal.id:
            raise BoardError(
                "dependencia_invalida",
                "Las tareas de las que depende deben existir y pertenecer al mismo canal",
                422,
            )
        objetivos.append(objetivo)
    await db.execute(select(BoardChannel.id).where(BoardChannel.id == canal.id).with_for_update())
    await db.refresh(canal, attribute_names=["next_number"])
    numero = canal.next_number
    canal.next_number = numero + 1
    task = BoardTask(
        channel_id=canal.id,
        number=numero,
        title=titulo[:512],
        body=(body or "").strip(),
        priority=priority,
        labels=[str(x)[:64] for x in (labels or [])][:50],
        created_by_user_id=creator_user.id if creator_user is not None else None,
        created_by_agent_id=creator_agent.id if creator_agent is not None else None,
    )
    db.add(task)
    await db.flush()
    await add_post(
        db,
        task,
        kind="report",
        body=task.body or task.title,
        author_user=creator_user,
        author_agent=creator_agent,
        auditar_post=False,
    )
    for objetivo in objetivos:
        db.add(BoardTaskDep(task_id=task.id, depends_on_task_id=objetivo.id))
    await db.flush()
    await block_if_failed_dependency(db, task)
    canal.last_activity_at = utcnow()
    await auditar(
        db,
        "board.task.create",
        "board_task",
        task.id,
        target_name=task.title,
        actor=creator_user or creator_agent,
        ip=ip,
        details={"number": numero, "priority": priority},
    )
    if avisos is not None:
        avisos.avisar(canal.id, task.id)
    return task


async def update_task(
    db: AsyncSession,
    task: BoardTask,
    *,
    title: str | None = None,
    body: str | None = None,
    priority: int | None = None,
    labels: list[str] | None = None,
    actor: Actor = None,
    avisos: Avisos | None = None,
    ip: str | None = None,
) -> BoardTask:
    if task.status != "ready":
        raise BoardError("estado_invalido", "Solo se edita una tarea que aún no fue asignada", 409)
    if title is not None:
        if not title.strip():
            raise BoardError("titulo_invalido", "La tarea necesita un título", 422)
        task.title = title.strip()[:512]
    if body is not None:
        task.body = body.strip()
    if priority is not None:
        task.priority = priority
    if labels is not None:
        task.labels = [str(x)[:64] for x in labels][:50]
    await db.flush()
    await auditar(db, "board.task.update", "board_task", task.id, target_name=task.title, actor=actor, ip=ip)
    if avisos is not None:
        avisos.avisar(task.channel_id, task.id)
    return task


async def add_dependency(
    db: AsyncSession,
    task: BoardTask,
    depends_on_id: str,
    *,
    actor: Actor = None,
    avisos: Avisos | None = None,
    ip: str | None = None,
) -> BoardTask:
    if task.status not in ("ready", "blocked"):
        raise BoardError("estado_invalido", "Ya se asignó la tarea; no se le agregan dependencias", 409)
    objetivo = await get_task(db, depends_on_id)
    if objetivo is None or objetivo.channel_id != task.channel_id or objetivo.id == task.id:
        raise BoardError("dependencia_invalida", "Debe ser una tarea del mismo canal y distinta de esta", 422)
    repetida = await db.scalar(
        select(BoardTaskDep.task_id).where(
            BoardTaskDep.task_id == task.id, BoardTaskDep.depends_on_task_id == objetivo.id
        )
    )
    if repetida:
        raise BoardError("dependencia_repetida", "La dependencia ya existe", 409)
    if await _crea_ciclo(db, task.id, objetivo.id):
        raise BoardError("dependencia_ciclica", "La dependencia crearía un ciclo", 422)
    db.add(BoardTaskDep(task_id=task.id, depends_on_task_id=objetivo.id))
    await db.flush()
    await system_post(db, task, f"Depende de #{objetivo.number} «{objetivo.title}».")
    await block_if_failed_dependency(db, task)
    await auditar(
        db,
        "board.task.dependency.add",
        "board_task",
        task.id,
        target_name=task.title,
        actor=actor,
        ip=ip,
        details={"depends_on": objetivo.id, "depends_on_number": objetivo.number},
    )
    if avisos is not None:
        avisos.avisar(task.channel_id, task.id)
    return task


async def remove_dependency(
    db: AsyncSession,
    task: BoardTask,
    depends_on_id: str,
    *,
    actor: Actor = None,
    avisos: Avisos | None = None,
    ip: str | None = None,
) -> None:
    if task.status not in ("ready", "blocked"):
        raise BoardError("estado_invalido", "Ya se asignó la tarea; no se le quitan dependencias", 409)
    objetivo = await get_task(db, depends_on_id)
    if objetivo is None or objetivo.channel_id != task.channel_id:
        raise BoardError("dependencia_inexistente", "La dependencia no existe", 404)
    borradas = await db.execute(
        delete(BoardTaskDep).where(BoardTaskDep.task_id == task.id, BoardTaskDep.depends_on_task_id == objetivo.id)
    )
    if not borradas.rowcount:
        raise BoardError("dependencia_inexistente", "La dependencia no existe", 404)
    await system_post(db, task, f"Ya no depende de #{objetivo.number} «{objetivo.title}».")
    await auditar(
        db,
        "board.task.dependency.remove",
        "board_task",
        task.id,
        target_name=task.title,
        actor=actor,
        ip=ip,
        details={"depends_on": objetivo.id},
    )
    if avisos is not None:
        avisos.avisar(task.channel_id, task.id)


async def block(
    db: AsyncSession,
    task: BoardTask,
    motivo: str,
    *,
    actor_user: User | None = None,
    actor_agent: Agent | None = None,
    avisos: Avisos | None = None,
    ip: str | None = None,
) -> BoardTask:
    if task.status not in ACTIVA:
        raise BoardError("estado_invalido", "Solo se bloquea una tarea asignada o en curso", 409)
    texto = motivo.strip()
    if not texto:
        raise BoardError("motivo_vacio", "Indica el motivo del bloqueo", 422)
    task.status = "blocked"
    task.blocked_reason = texto[:2000]
    await add_post(
        db, task, kind="update", body=f"⛔ Bloqueada: {texto}", author_user=actor_user, author_agent=actor_agent
    )
    await auditar(
        db,
        "board.task.block",
        "board_task",
        task.id,
        target_name=task.title,
        actor=actor_user or actor_agent,
        ip=ip,
        details={"reason": texto[:500]},
    )
    if avisos is not None:
        avisos.avisar(task.channel_id, task.id)
    return task


async def unblock(
    db: AsyncSession,
    task: BoardTask,
    *,
    actor: Actor = None,
    avisos: Avisos | None = None,
    ip: str | None = None,
) -> BoardTask:
    if task.status != "blocked":
        raise BoardError("estado_invalido", "La tarea no está bloqueada", 409)
    fallidas = await _failed_dependencies(db, task)
    if fallidas:
        raise BoardError(
            "dependencia_fallida",
            "La tarea sigue dependiendo de una tarea fallida o cancelada: " + _motivo_dependencias(fallidas),
            409,
        )
    task.status = "ready"
    task.blocked_reason = None
    task.assigned_agent_id = None
    await system_post(db, task, "Desbloqueada: vuelve a la lista.")
    await auditar(db, "board.task.unblock", "board_task", task.id, target_name=task.title, actor=actor, ip=ip)
    if avisos is not None:
        avisos.avisar(task.channel_id, task.id)
    return task


async def execution_to_cancel(db: AsyncSession, task: BoardTask) -> str | None:
    if not task.last_execution_task_id:
        return None
    estado = await db.scalar(select(Task.status).where(Task.id == task.last_execution_task_id))
    return task.last_execution_task_id if estado in VIVAS_EJECUCION else None


async def cancel(
    db: AsyncSession,
    task: BoardTask,
    *,
    actor: Actor = None,
    avisos: Avisos | None = None,
    ip: str | None = None,
) -> str | None:
    if task.status in BOARD_TERMINAL_STATUSES:
        raise BoardError("estado_invalido", "La tarea ya terminó", 409)
    ejecucion = await execution_to_cancel(db, task)
    task.status = "cancelled"
    task.blocked_reason = None
    task.completed_at = utcnow()
    await db.flush()
    await system_post(db, task, "Cancelada.")
    await auditar(db, "board.task.cancel", "board_task", task.id, target_name=task.title, actor=actor, ip=ip)
    if avisos is not None:
        avisos.avisar(task.channel_id, task.id)
    return ejecucion


async def requeue(
    db: AsyncSession,
    task: BoardTask,
    *,
    actor: Actor = None,
    avisos: Avisos | None = None,
    ip: str | None = None,
) -> BoardTask:
    if task.status != "failed":
        raise BoardError("estado_invalido", "Solo vuelve a la lista una tarea fallida", 409)
    task.status = "ready"
    task.attempt_count = 0
    task.blocked_reason = None
    task.assigned_agent_id = None
    task.result = None
    task.completed_at = None
    await db.flush()
    await system_post(db, task, "Vuelve a la lista para un nuevo intento.")
    await auditar(db, "board.task.requeue", "board_task", task.id, target_name=task.title, actor=actor, ip=ip)
    if avisos is not None:
        avisos.avisar(task.channel_id, task.id)
    return task


async def deliver(
    db: AsyncSession,
    task: BoardTask,
    resultado: str,
    *,
    actor_agent: Agent,
    avisos: Avisos | None = None,
    ip: str | None = None,
) -> BoardTask:
    if task.status not in ACTIVA:
        raise BoardError("estado_invalido", "La tarea no está en curso", 409)
    texto = resultado.strip()
    if not texto:
        raise BoardError("resultado_vacio", "Indica el resultado", 422)
    await add_post(db, task, kind="result", body=texto, author_agent=actor_agent, ip=ip)
    task.result = texto
    task.blocked_reason = None
    task.status = "done"
    task.completed_at = utcnow()
    await db.flush()
    await auditar(db, "board.task.complete", "board_task", task.id, target_name=task.title, actor=actor_agent, ip=ip)
    if avisos is not None:
        avisos.avisar(task.channel_id, task.id)
    return task


def build_prompt(
    task: BoardTask,
    canal: BoardChannel,
    dependencias: list[tuple[BoardTask, str]],
    posts: list[BoardPost],
) -> str:
    lineas = [
        f"Tarea #{task.number} del tablero «{canal.name}»: {task.title}",
        "",
        "Pedido:",
        task.body or "(sin descripción)",
        "",
    ]
    if dependencias:
        lineas.append("Dependencias ya completadas:")
        for dep, resultado in dependencias:
            texto = (resultado or "").strip()
            if len(texto) > 1500:
                texto = texto[:1500] + "…"
            lineas.append(f"- #{dep.number} «{dep.title}» — Resultado: {texto or '(sin resultado)'}")
        lineas.append("")
    hilo = [p for p in posts if p.kind != "report"]
    if hilo:
        lineas.append("Hilo previo:")
        for post in hilo:
            lineas.append(f"- [{post.kind}] {post.body}")
        lineas.append("")
    lineas += [
        "Instrucciones:",
        "- Publica avances reales con hq_board_publicar.",
        "- Entrega el resultado con hq_board_entregar.",
        "- Si no puedes continuar, usa hq_board_bloquear indicando el motivo.",
    ]
    return "\n".join(lineas)
