from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from unittest.mock import patch

import pytest
from conftest import requires_database
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from hermeshq.config import Settings
from hermeshq.core.security import get_current_user, require_admin
from hermeshq.database import get_db_session
from hermeshq.models.activity import ActivityLog
from hermeshq.models.agent import Agent
from hermeshq.models.audit_log import AuditLog
from hermeshq.models.base import utcnow
from hermeshq.models.board import BoardChannel, BoardTask
from hermeshq.models.node import Node
from hermeshq.models.task import Task
from hermeshq.models.task_execution import TaskExecutionAttempt
from hermeshq.models.user import User
from hermeshq.routers import board as board_router
from hermeshq.routers import board_control, board_internal, internal_control
from hermeshq.services import admision, board, board_assigner, external_actions
from hermeshq.services.agent_supervisor import AgentSupervisor
from hermeshq.services.board import BoardError
from hermeshq.services.hermes_runtime import toolsets_efectivos_para_el_runtime
from hermeshq.services.runtime_profiles import STANDARD_ENABLED_TOOLSETS
from hermeshq.services.task_lanes import task_class, task_class_expression
from tests.test_durable_queue_lanes import make_supervisor, settings_with, wait_until

pytestmark = [pytest.mark.integration, requires_database]


async def _usuario(db, nombre: str, rol: str = "user") -> User:
    user = User(username=f"{nombre}-{uuid.uuid4().hex[:6]}", display_name=nombre.title(), password_hash="x", role=rol)
    db.add(user)
    await db.flush()
    return user


async def _agente(db, node: Node, nombre: str, *, status: str = "running") -> Agent:
    agent = Agent(
        node_id=node.id,
        name=nombre,
        slug=f"{nombre.lower()}-{uuid.uuid4().hex[:6]}",
        workspace_path=f"/tmp/{nombre.lower()}",
        status=status,
    )
    db.add(agent)
    await db.flush()
    return agent


@pytest.fixture
async def nodo(db_session) -> Node:
    node = Node(name=f"board-{uuid.uuid4().hex[:6]}", hostname="board-node")
    db_session.add(node)
    await db_session.flush()
    return node


@pytest.fixture
async def admin(db_session) -> User:
    return await _usuario(db_session, "admin", rol="admin")


async def _canal(
    db, admin: User, agentes: list[Agent], usuarios: list[User] | None = None, nombre: str = "Operaciones"
):
    canal, _ = await board.create_channel(
        db, name=nombre, agent_ids=[a.id for a in agentes], user_ids=[u.id for u in usuarios or []], actor=admin
    )
    await db.commit()
    return canal


async def _tarea(db, canal: BoardChannel, titulo: str, cuerpo: str = "", **extra) -> BoardTask:
    tarea = await board.create_task(db, canal, title=titulo, body=cuerpo, creator_user=None, **extra)
    await db.commit()
    return tarea


async def _deshacer(db, *objetos) -> None:
    await db.rollback()
    for objeto in objetos:
        await db.refresh(objeto)


async def _recargar(db, tarea: BoardTask) -> BoardTask:
    await db.refresh(tarea)
    return tarea


async def _fallar_ejecucion(db, tarea: BoardTask, mensaje: str = "boom") -> None:
    ejecucion = await db.get(Task, tarea.last_execution_task_id)
    ejecucion.status = "failed"
    ejecucion.error_message = mensaje
    await db.commit()


async def _acciones_de_auditoria(db, target_id: str) -> list[str]:
    filas = await db.execute(
        select(AuditLog.action).where(AuditLog.target_id == target_id).order_by(AuditLog.created_at)
    )
    return list(filas.scalars().all())


def _fabrica(db_engine) -> async_sessionmaker[AsyncSession]:
    engine, _ = db_engine
    return async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def _reclama(supervisor: AgentSupervisor) -> str | None:
    reclamada = await supervisor._claim_next_task()
    return None if reclamada is None else reclamada[0]


async def _termina(db_engine, supervisor: AgentSupervisor, *task_ids: str) -> None:
    async with _fabrica(db_engine)() as session:
        for task_id in task_ids:
            await session.execute(update(Task).where(Task.id == task_id).values(status="completed"))
        await session.commit()
    for task_id in task_ids:
        supervisor._admision.liberar(supervisor._active_classes.pop(task_id))


async def _clases_admitidas(db_engine) -> dict[str, str]:
    async with _fabrica(db_engine)() as session:
        tareas = (await session.scalars(select(Task))).all()
        return {t.id: t.metadata_json["admision"]["clase"] for t in tareas}


async def _intento_vivo(db, tarea: BoardTask) -> TaskExecutionAttempt:
    intento = TaskExecutionAttempt(
        task_id=tarea.last_execution_task_id,
        execution_id=f"exec-{uuid.uuid4().hex[:8]}",
        state="running",
        lease_generation=1,
        lease_expires_at=utcnow() + timedelta(hours=1),
    )
    db.add(intento)
    await db.commit()
    return intento


def _cabeceras(intento: TaskExecutionAttempt, *, generacion: int | None = None) -> dict[str, str]:
    return {
        external_actions.ATTEMPT_HEADER: intento.attempt_id,
        external_actions.GENERATION_HEADER: str(intento.lease_generation if generacion is None else generacion),
    }


class TestCanales:
    async def test_miembros_toolset_y_acceso(self, db_session, nodo, admin) -> None:
        miembro = await _usuario(db_session, "mia")
        ajeno = await _usuario(db_session, "otro")
        agente = await _agente(db_session, nodo, "Agente Uno")

        canal, cambiados = await board.create_channel(
            db_session, name="  Operaciones Ñandú ", agent_ids=[agente.id], user_ids=[miembro.id], actor=admin
        )
        await db_session.commit()

        assert canal.slug == "operaciones-nandu"
        assert cambiados == [agente]
        assert board.BOARD_TOOLSET in agente.enabled_toolsets
        assert await board.channel_agent_ids(db_session, canal.id) == [agente.id]
        assert await board.channel_user_ids(db_session, canal.id) == [miembro.id]
        assert await board.user_can_access(db_session, admin, canal.id)
        assert await board.user_can_access(db_session, miembro, canal.id)
        assert not await board.user_can_access(db_session, ajeno, canal.id)
        assert [c.id for c in await board.visible_channels(db_session, ajeno)] == []
        assert [c.id for c in await board.visible_channels(db_session, miembro)] == [canal.id]
        assert await board.agent_channels(db_session, agente.id) == [canal]

        with pytest.raises(BoardError) as sin_acceso:
            await board.require_channel(db_session, ajeno, canal.id)
        assert (sin_acceso.value.codigo, sin_acceso.value.status) == ("canal_inexistente", 404)

        with pytest.raises(BoardError) as no_miembro:
            await board.require_agent_member(db_session, uuid.uuid4(), canal.id)
        assert no_miembro.value.status == 403

        with pytest.raises(BoardError) as repetido:
            await board.create_channel(db_session, name="Otro", slug=canal.slug)
        assert repetido.value.status == 409
        await db_session.rollback()

        with pytest.raises(BoardError) as agente_malo:
            await board.create_channel(db_session, name="Otro", agent_ids=[str(uuid.uuid4())])
        assert agente_malo.value.status == 422
        await db_session.rollback()

    async def test_entrar_en_un_canal_no_le_quita_las_herramientas_a_un_agente_de_acceso_completo(
        self, db_session, nodo, admin
    ) -> None:
        tecnico = await _agente(db_session, nodo, "Agente Tecnico")
        tecnico.runtime_profile = "technical"
        tecnico.enabled_toolsets = []
        estandar = await _agente(db_session, nodo, "Agente Estandar")
        estandar.runtime_profile = "standard"
        estandar.enabled_toolsets = list(STANDARD_ENABLED_TOOLSETS)
        await db_session.commit()

        await _canal(db_session, admin, [tecnico, estandar])

        assert tecnico.enabled_toolsets == [board.BOARD_TOOLSET]
        efectivos = toolsets_efectivos_para_el_runtime(tecnico.runtime_profile, tecnico.enabled_toolsets, None)[0]
        assert efectivos == []
        del_estandar = toolsets_efectivos_para_el_runtime(estandar.runtime_profile, estandar.enabled_toolsets, None)[0]
        assert del_estandar == [*STANDARD_ENABLED_TOOLSETS, board.BOARD_TOOLSET]

    async def test_quitar_el_agente_retira_el_toolset(self, db_session, nodo, admin) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente])
        otro = await _canal(db_session, admin, [agente], nombre="Soporte")

        cambiados = await board.set_channel_agents(db_session, canal, [], actor=admin)
        await db_session.commit()
        assert cambiados == []
        assert board.BOARD_TOOLSET in agente.enabled_toolsets
        assert await board.agent_channels(db_session, agente.id) == [otro]

        cambiados = await board.set_channel_agents(db_session, otro, [], actor=admin)
        await db_session.commit()
        assert cambiados == [agente]
        assert board.BOARD_TOOLSET not in agente.enabled_toolsets
        assert await board.agent_channels(db_session, agente.id) == []

    async def test_borrar_canal_exige_que_no_queden_tareas_vivas(self, db_session, nodo, admin) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente])
        tarea = await _tarea(db_session, canal, "Pendiente")

        with pytest.raises(BoardError) as vivas:
            await board.delete_channel(db_session, canal, actor=admin)
        assert vivas.value.status == 409
        await _deshacer(db_session, admin, canal, agente, tarea)

        await board.cancel(db_session, await _recargar(db_session, tarea), actor=admin)
        await db_session.commit()
        await board.delete_channel(db_session, canal, actor=admin)
        await db_session.commit()
        assert await board.get_channel(db_session, canal.id) is None
        assert board.BOARD_TOOLSET not in agente.enabled_toolsets


class TestTareas:
    async def test_numera_por_canal_y_abre_el_hilo_con_el_pedido(self, db_session, nodo, admin) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente])
        miembro = await _usuario(db_session, "mia")

        primera = await board.create_task(
            db_session, canal, title=" Primera ", body="Cuerpo de la primera", creator_user=admin
        )
        segunda = await board.create_task(db_session, canal, title="Segunda", creator_user=miembro)
        tercera = await board.create_task(db_session, canal, title="Delegada", creator_agent=agente)
        await db_session.commit()

        assert (primera.number, segunda.number, tercera.number) == (1, 2, 3)
        assert canal.next_number == 4
        hilo = await board.posts_of(db_session, primera.id)
        assert [(p.kind, p.author_type, p.author_user_id, p.body) for p in hilo] == [
            ("report", "user", admin.id, "Cuerpo de la primera")
        ]
        assert (await board.posts_of(db_session, tercera.id))[0].author_agent_id == agente.id
        assert "board.task.create" in await _acciones_de_auditoria(db_session, primera.id)
        assert "board.post.create" not in await _acciones_de_auditoria(db_session, primera.id)
        assert await board.open_task_count(db_session, canal.id) == 3

    async def test_dependencias_validaciones(self, db_session, nodo, admin) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente])
        otro_canal = await _canal(db_session, admin, [agente], nombre="Soporte")
        primera = await _tarea(db_session, canal, "Primera")
        segunda = await _tarea(db_session, canal, "Segunda", depends_on=[primera.id])
        ajena = await _tarea(db_session, otro_canal, "Ajena")

        assert [d.id for d in await board.dependencies_of(db_session, segunda.id)] == [primera.id]
        assert [d.id for d in await board.unsatisfied_dependencies(db_session, segunda)] == [primera.id]
        assert [d.id for d in await board.dependents_of(db_session, primera.id)] == [segunda.id]

        with pytest.raises(BoardError) as ciclo:
            await board.add_dependency(db_session, await _recargar(db_session, primera), segunda.id, actor=admin)
        assert ciclo.value.codigo == "dependencia_ciclica"
        await _deshacer(db_session, admin, primera, segunda, ajena)

        with pytest.raises(BoardError) as misma:
            await board.add_dependency(db_session, await _recargar(db_session, segunda), segunda.id, actor=admin)
        assert misma.value.codigo == "dependencia_invalida"
        await _deshacer(db_session, admin, primera, segunda, ajena)

        with pytest.raises(BoardError) as de_otro_canal:
            await board.add_dependency(db_session, await _recargar(db_session, segunda), ajena.id, actor=admin)
        assert de_otro_canal.value.codigo == "dependencia_invalida"
        await _deshacer(db_session, admin, primera, segunda, ajena)

        with pytest.raises(BoardError) as repetida:
            await board.add_dependency(db_session, await _recargar(db_session, segunda), primera.id, actor=admin)
        assert repetida.value.codigo == "dependencia_repetida"
        await _deshacer(db_session, admin, primera, segunda, ajena)

        await board.remove_dependency(db_session, await _recargar(db_session, segunda), primera.id, actor=admin)
        await db_session.commit()
        assert await board.dependencies_of(db_session, segunda.id) == []

        with pytest.raises(BoardError) as inexistente:
            await board.remove_dependency(db_session, await _recargar(db_session, segunda), primera.id, actor=admin)
        assert inexistente.value.status == 404

    async def test_solo_se_edita_mientras_no_esta_asignada(self, db_session, nodo, admin) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente])
        otra = await _tarea(db_session, canal, "Otra")
        tarea = await _tarea(db_session, canal, "Original", priority=8, labels=["a"])
        tarea = await board.update_task(db_session, tarea, title="Cambiada", priority=1, actor=admin)
        await db_session.commit()
        assert (tarea.title, tarea.priority, tarea.labels) == ("Cambiada", 1, ["a"])

        await board_assigner.assign(db_session, await _recargar(db_session, tarea), agente)
        await db_session.commit()
        with pytest.raises(BoardError) as editada:
            await board.update_task(db_session, await _recargar(db_session, tarea), title="Ya no", actor=admin)
        assert editada.value.status == 409
        await _deshacer(db_session, admin, tarea, otra)
        with pytest.raises(BoardError) as dependencia:
            await board.add_dependency(db_session, await _recargar(db_session, tarea), otra.id, actor=admin)
        assert dependencia.value.status == 409

    async def test_una_tarea_creada_encima_de_una_fallida_nace_bloqueada(self, db_session, nodo, admin) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente])
        fallida = await _tarea(db_session, canal, "Fallida")
        fallida.status = "failed"
        await db_session.commit()
        dependiente = await _tarea(db_session, canal, "Dependiente", depends_on=[fallida.id])
        await db_session.commit()
        assert dependiente.status == "blocked"
        assert "#1" in dependiente.blocked_reason and "fallida" in dependiente.blocked_reason

        libre = await _tarea(db_session, canal, "Libre")
        await board.add_dependency(db_session, libre, fallida.id, actor=admin)
        await db_session.commit()
        assert libre.status == "blocked"


class TestAsignador:
    async def test_acepta_dependencia_mientras_se_asigna_su_predecesora(self, db_session, nodo, admin):
        agente = await _agente(db_session, nodo, "Agente")
        canal = await _canal(db_session, admin, [agente])
        primera = await _tarea(db_session, canal, "Primera", "A")
        await db_session.commit()
        original = board_assigner.assign

        async def con_dependencia(*args):
            async with AsyncSession(db_session.bind, expire_on_commit=False) as otra:
                await otra.execute(text("SET LOCAL lock_timeout = '1s'"))
                destino = await otra.get(BoardChannel, canal.id)
                await board.create_task(otra, destino, title="Segunda", depends_on=[primera.id])
                await otra.commit()
            return await original(*args)

        with patch.object(board_assigner, "assign", con_dependencia):
            assert await board_assigner.assign_ready(db_session, 1)
        await db_session.commit()
        assert primera.status == "assigned"
        assert await board_assigner.assignables(db_session, 10) == []

    async def test_reparte_una_por_agente_y_refleja_la_ejecucion(self, db_session, nodo, admin) -> None:
        uno = await _agente(db_session, nodo, "Agente Uno")
        dos = await _agente(db_session, nodo, "Agente Dos")
        canal = await _canal(db_session, admin, [uno, dos])
        tareas = [await _tarea(db_session, canal, f"Tarea {n}", f"Cuerpo {n}") for n in (1, 2, 3)]

        assert await board_assigner.assign_ready(db_session, 4) is True
        await db_session.commit()

        asignadas = {t.assigned_agent_id for t in tareas if t.status == "assigned"}
        assert len(asignadas) == 2
        assert asignadas == {uno.id, dos.id}
        assert sum(t.status == "ready" for t in tareas) == 1
        for tarea in tareas:
            assert tarea.attempt_count == (1 if tarea.status == "assigned" else 0)
        assert await board_assigner.assign_ready(db_session, 4) is False

        primera = next(t for t in tareas if t.status == "assigned")
        ejecucion = await db_session.get(Task, primera.last_execution_task_id)
        assert ejecucion.agent_id == primera.assigned_agent_id
        assert task_class(ejecucion) == admision.SEGUNDO_PLANO
        assert "[Tablero #1]" in ejecucion.title and "Tarea 1" in ejecucion.title and "Cuerpo" in ejecucion.prompt
        assert ejecucion.metadata_json["board_task_id"] == primera.id
        assert [p.body for p in await board.posts_of(db_session, primera.id)][-1].startswith("Asignada a ")

        ejecucion.status = "running"
        await db_session.commit()
        assert await board_assigner.reconcile(db_session) is True
        assert (await _recargar(db_session, primera)).status == "in_progress"
        assert await board_assigner.reconcile(db_session) is False

        ejecucion.status = "completed"
        ejecucion.response = "Resultado final"
        await db_session.commit()
        assert await board_assigner.reconcile(db_session) is True
        primera = await _recargar(db_session, primera)
        assert (primera.status, primera.result) == ("done", "Resultado final")
        assert [p.kind for p in await board.posts_of(db_session, primera.id)] == ["report", "system", "result"]
        assert "board.task.complete" in await _acciones_de_auditoria(db_session, primera.id)
        assert await board_assigner.reconcile(db_session) is False

        assert await board_assigner.assign_ready(db_session, 4) is True
        await db_session.commit()
        assert sum(t.status == "assigned" for t in tareas) == 2

    async def test_un_fallo_reintenta_hasta_el_tope(self, db_session, nodo, admin) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente])
        tarea = await _tarea(db_session, canal, "Delicada")

        for intento in (1, 2):
            await board_assigner.assign(db_session, await _recargar(db_session, tarea), agente)
            await db_session.commit()
            await _fallar_ejecucion(db_session, tarea, f"fallo {intento}")
            assert await board_assigner.reconcile(db_session) is True
            tarea = await _recargar(db_session, tarea)
            assert (tarea.status, tarea.attempt_count, tarea.assigned_agent_id) == ("ready", intento, None)
            assert f"Falló el intento {intento}" in (await board.posts_of(db_session, tarea.id))[-1].body

        await board_assigner.assign(db_session, tarea, agente)
        await db_session.commit()
        await _fallar_ejecucion(db_session, tarea, "fallo 3")
        assert await board_assigner.reconcile(db_session) is True
        tarea = await _recargar(db_session, tarea)
        assert (tarea.status, tarea.attempt_count) == ("failed", 3)
        assert "Falló definitivamente tras 3 intentos" in (await board.posts_of(db_session, tarea.id))[-1].body
        assert await board_assigner.reconcile(db_session) is False

        await board.requeue(db_session, tarea, actor=admin)
        await db_session.commit()
        tarea = await _recargar(db_session, tarea)
        assert (tarea.status, tarea.attempt_count, tarea.completed_at) == ("ready", 0, None)

    async def test_si_la_ejecucion_desaparece_vuelve_a_la_lista(self, db_session, nodo, admin) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente])
        tarea = await _tarea(db_session, canal, "Huérfana")
        await board_assigner.assign(db_session, tarea, agente)
        await db_session.commit()

        await db_session.delete(await db_session.get(Task, tarea.last_execution_task_id))
        await db_session.commit()
        assert await board_assigner.reconcile(db_session) is True
        assert (await _recargar(db_session, tarea)).status == "ready"

    async def test_una_dependencia_fallida_bloquea_a_la_dependiente(self, db_session, nodo, admin) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente])
        primera = await _tarea(db_session, canal, "Primera")
        segunda = await _tarea(db_session, canal, "Segunda", depends_on=[primera.id])

        assert segunda.status == "ready"

        for _ in range(3):
            await board_assigner.assign(db_session, await _recargar(db_session, primera), agente)
            await db_session.commit()
            await _fallar_ejecucion(db_session, primera)
            assert await board_assigner.reconcile(db_session) is True
        await db_session.commit()
        assert (await _recargar(db_session, primera)).status == "failed"
        assert (await _recargar(db_session, segunda)).status == "blocked"
        assert "#1" in segunda.blocked_reason

        with pytest.raises(BoardError) as sigue_bloqueada:
            await board.unblock(db_session, segunda, actor=admin)
        assert sigue_bloqueada.value.codigo == "dependencia_fallida"
        await _deshacer(db_session, admin, primera, segunda)

        await board.requeue(db_session, await _recargar(db_session, primera), actor=admin)
        segunda = await board.unblock(db_session, await _recargar(db_session, segunda), actor=admin)
        await db_session.commit()
        assert (primera.status, segunda.status) == ("ready", "ready")

        await board_assigner.assign_ready(db_session, 4)
        await db_session.commit()
        assert primera.status == "assigned"
        assert segunda.status == "ready"

    async def test_el_candidato_es_un_agente_activo_y_libre(self, db_session, nodo, admin) -> None:
        cargado = await _agente(db_session, nodo, "Agente Cargado")
        libre = await _agente(db_session, nodo, "Agente Libre")
        detenido = await _agente(db_session, nodo, "Agente Detenido", status="stopped")
        archivado = await _agente(db_session, nodo, "Agente Archivado")
        canal = await _canal(db_session, admin, [cargado, libre, detenido, archivado], nombre="Varios")
        archivado.is_archived = True
        db_session.add_all([Task(agent_id=cargado.id, prompt="chat"), Task(agent_id=cargado.id, prompt="otro")])
        await db_session.commit()

        pool = await board_assigner.candidates(db_session, canal.id)
        assert [(a.id, pendientes) for a, pendientes in pool] == [(libre.id, 0), (cargado.id, 2)]

        tarea = await _tarea(db_session, canal, "Reparto")
        assert await board_assigner.assign_ready(db_session, 4) is True
        await db_session.commit()
        assert tarea.assigned_agent_id == libre.id
        ocupado = await board_assigner.candidates(db_session, canal.id)
        assert [a.id for a, _ in ocupado] == [cargado.id]

        vacio = await _canal(db_session, admin, [], nombre="Vacío")
        assert await board_assigner.candidates(db_session, vacio.id) == []


class TestAgenteBloqueaYEntrega:
    async def test_bloqueo_desbloqueo_y_entrega(self, db_session, nodo, admin) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente])
        tarea = await _tarea(db_session, canal, "Con tropiezo")
        await board_assigner.assign(db_session, tarea, agente)
        await db_session.commit()

        with pytest.raises(BoardError) as sin_motivo:
            await board.block(db_session, tarea, "   ", actor_agent=agente)
        assert sin_motivo.value.status == 422

        tarea = await board.block(db_session, tarea, "Falta acceso al servidor", actor_agent=agente)
        await db_session.commit()
        assert (tarea.status, tarea.blocked_reason) == ("blocked", "Falta acceso al servidor")
        assert (await board.posts_of(db_session, tarea.id))[-1].body == "⛔ Bloqueada: Falta acceso al servidor"

        with pytest.raises(BoardError) as ya_bloqueada:
            await board.block(db_session, tarea, "otra vez", actor_agent=agente)
        assert ya_bloqueada.value.status == 409
        await _deshacer(db_session, agente, tarea, admin)
        with pytest.raises(BoardError) as no_activa:
            await board.deliver(db_session, tarea, "Listo", actor_agent=agente)
        assert no_activa.value.status == 409
        await _deshacer(db_session, agente, tarea, admin)

        await board.unblock(db_session, tarea, actor=admin)
        await db_session.commit()
        await board_assigner.assign_ready(db_session, 4)
        await db_session.commit()
        tarea = await _recargar(db_session, tarea)
        assert (tarea.status, tarea.attempt_count) == ("assigned", 2)

        with pytest.raises(BoardError) as vacio:
            await board.deliver(db_session, tarea, " ", actor_agent=agente)
        assert vacio.value.status == 422
        await _deshacer(db_session, agente, tarea, admin)

        tarea = await board.deliver(db_session, tarea, "Resuelto: era el disco", actor_agent=agente)
        await db_session.commit()
        assert (tarea.status, tarea.result) == ("done", "Resuelto: era el disco")
        assert await board.has_result(db_session, tarea) is True

        await _fallar_ejecucion(db_session, tarea, "falló después de entregar")
        assert await board_assigner.reconcile(db_session) is False
        assert (await _recargar(db_session, tarea)).status == "done"

    async def test_cancelar(self, db_session, nodo, admin) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente])
        tarea = await _tarea(db_session, canal, "Por cancelar")
        await board_assigner.assign(db_session, tarea, agente)
        await db_session.commit()

        ejecucion = await board.cancel(db_session, tarea, actor=admin)
        await db_session.commit()
        assert ejecucion == tarea.last_execution_task_id
        assert (await _recargar(db_session, tarea)).status == "cancelled"
        assert await board.open_task_count(db_session, canal.id) == 0

        with pytest.raises(BoardError) as ya_termino:
            await board.cancel(db_session, tarea, actor=admin)
        assert ya_termino.value.status == 409
        await _deshacer(db_session, admin, tarea)
        with pytest.raises(BoardError) as no_fallida:
            await board.requeue(db_session, tarea, actor=admin)
        assert no_fallida.value.status == 409

    async def test_una_ejecucion_cancelada_cierra_la_tarea(self, db_session, nodo, admin) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente])
        tarea = await _tarea(db_session, canal, "Cancelada por fuera")
        await board_assigner.assign(db_session, tarea, agente)
        await db_session.commit()
        ejecucion = await db_session.get(Task, tarea.last_execution_task_id)
        ejecucion.status = "cancelled"
        await db_session.commit()
        assert await board_assigner.reconcile(db_session) is True
        assert (await _recargar(db_session, tarea)).status == "cancelled"


class TestClaseSqlDeLasEjecuciones:
    async def test_la_expresion_sql_clasifica_igual_que_el_clasificador_de_python(self, db_session, nodo) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        casos = {
            "chat": {},
            "cron": {"scheduled": True},
            "trabajo": {"background_job": True},
            "tablero": {"board_task_id": str(uuid.uuid4()), "title": "x"},
            "tablero_sin_id": {"board_task_id": ""},
        }
        esperado = {}
        for nombre, metadata in casos.items():
            tarea = Task(agent_id=agente.id, prompt=nombre, metadata_json=metadata)
            db_session.add(tarea)
            await db_session.flush()
            esperado[tarea.id] = task_class(tarea)
        await db_session.commit()

        filas = await db_session.execute(select(Task.id, task_class_expression(Task)))
        assert dict(filas.all()) == esperado
        assert set(esperado.values()) == {admision.CHAT, admision.CRON, admision.SEGUNDO_PLANO}


class TestElChatEntraConElTableroLleno:
    async def test_un_chat_de_otro_agente_no_espera_al_tablero(self, db_engine, db_session, nodo, admin) -> None:
        uno = await _agente(db_session, nodo, "Agente Uno")
        dos = await _agente(db_session, nodo, "Agente Dos")
        tres = await _agente(db_session, nodo, "Agente Tres")
        canal = await _canal(db_session, admin, [uno, dos, tres], nombre="Saturación")
        ejecuciones = []
        for numero, agente in ((1, uno), (2, dos)):
            tarea = await _tarea(db_session, canal, f"Tablero {numero}")
            await board_assigner.assign(db_session, tarea, agente)
            ejecuciones.append(tarea.last_execution_task_id)
        chat = Task(agent_id=tres.id, prompt="chat", queued_at=utcnow() + timedelta(milliseconds=50))
        db_session.add(chat)
        await db_session.commit()

        ajustes = settings_with(concurrency_semaphore=2)
        with patch("hermeshq.services.agent_supervisor.get_settings", return_value=ajustes):
            supervisor = make_supervisor(_fabrica(db_engine))
            assert await _reclama(supervisor) == ejecuciones[0]
            assert supervisor._admitted_classes() == [admision.CHAT, admision.CRON]
            assert await _reclama(supervisor) == chat.id
            assert supervisor._admitted_classes() == []
            assert await supervisor._claim_next_task() is None
            await _termina(db_engine, supervisor, ejecuciones[0], chat.id)
            assert await _reclama(supervisor) == ejecuciones[1]

        assert await _clases_admitidas(db_engine) == {
            ejecuciones[0]: admision.SEGUNDO_PLANO,
            ejecuciones[1]: admision.SEGUNDO_PLANO,
            chat.id: admision.CHAT,
        }

    async def test_con_carriles_paralelos_el_chat_del_mismo_agente_entra_por_la_reserva(
        self, db_engine, db_session, nodo, admin
    ) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente], nombre="Reserva")
        ejecuciones = []
        for numero in (1, 2):
            tarea = await _tarea(db_session, canal, f"Tablero {numero}")
            await board_assigner.assign(db_session, tarea, agente)
            ejecuciones.append(tarea.last_execution_task_id)
        chat = Task(agent_id=agente.id, prompt="chat", queued_at=utcnow() + timedelta(milliseconds=50))
        db_session.add(chat)
        await db_session.commit()

        ajustes = settings_with(concurrency_semaphore=2, concurrency_interactive_reserve=1, task_parallel_lanes=True)
        with patch("hermeshq.services.agent_supervisor.get_settings", return_value=ajustes):
            supervisor = make_supervisor(_fabrica(db_engine))
            assert await _reclama(supervisor) == ejecuciones[0]
            assert supervisor._admitted_classes() == [admision.CHAT]
            assert await _reclama(supervisor) == chat.id
            assert supervisor._admitted_classes() == []
            assert await supervisor._claim_next_task() is None
            await _termina(db_engine, supervisor, chat.id)
            assert supervisor._admitted_classes() == [admision.CHAT]
            assert await supervisor._claim_next_task() is None
            await _termina(db_engine, supervisor, ejecuciones[0])
            assert await _reclama(supervisor) == ejecuciones[1]

        async with _fabrica(db_engine)() as session:
            carriles = dict((await session.execute(select(Task.id, Task.execution_lane))).all())
        assert carriles == {
            ejecuciones[0]: admision.SEGUNDO_PLANO,
            ejecuciones[1]: admision.SEGUNDO_PLANO,
            chat.id: admision.CHAT,
        }

    async def test_por_defecto_el_chat_del_mismo_agente_corre_junto_a_su_tarea_de_tablero(
        self, db_engine, db_session, nodo, admin
    ) -> None:
        assert Settings.model_fields["task_parallel_lanes"].default is True
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente], nombre="Por defecto")
        ejecuciones = []
        for numero in (1, 2):
            tarea = await _tarea(db_session, canal, f"Tablero {numero}")
            await board_assigner.assign(db_session, tarea, agente)
            ejecuciones.append(tarea.last_execution_task_id)
        chat = Task(agent_id=agente.id, prompt="chat", queued_at=utcnow() + timedelta(milliseconds=50))
        db_session.add(chat)
        await db_session.commit()

        ajustes = settings_with(concurrency_semaphore=8, task_parallel_lanes=True)
        with patch("hermeshq.services.agent_supervisor.get_settings", return_value=ajustes):
            supervisor = make_supervisor(_fabrica(db_engine))
            assert await _reclama(supervisor) == ejecuciones[0]
            assert await _reclama(supervisor) == chat.id
            assert supervisor._admitted_classes() == [admision.CHAT, admision.CRON, admision.SEGUNDO_PLANO]
            assert await _reclama(supervisor) is None

        async with _fabrica(db_engine)() as session:
            filas = await session.execute(
                select(Task.id, Task.execution_lane).where(Task.id.in_([ejecuciones[0], chat.id]))
            )
            carriles = dict(filas.all())
        assert carriles == {ejecuciones[0]: admision.SEGUNDO_PLANO, chat.id: admision.CHAT}


class TestApiInternaDeAgentes:
    BASE = "/api/internal/control/board"

    def _app(self, db, agente: Agent) -> FastAPI:
        agente_id = agente.id
        app = FastAPI()
        app.include_router(board_internal.internal_router, prefix="/api")

        async def _sesion() -> AsyncIterator:
            yield db

        async def _autenticado() -> Agent:
            return await db.get(Agent, agente_id)

        app.dependency_overrides[get_db_session] = _sesion
        app.dependency_overrides[board_internal.agente_autenticado] = _autenticado
        return app

    async def _escenario(self, db, nodo, admin):
        miembro = await _agente(db, nodo, "Agente Miembro")
        asignado = await _agente(db, nodo, "Agente Asignado")
        ajeno = await _agente(db, nodo, "Agente Ajeno")
        canal = await _canal(db, admin, [miembro, asignado], nombre="Interno")
        return miembro, asignado, ajeno, canal

    async def test_un_agente_que_no_es_miembro_no_ve_ni_crea(self, db_session, nodo, admin) -> None:
        _miembro, _asignado, ajeno, canal = await self._escenario(db_session, nodo, admin)
        ajena = await _tarea(db_session, canal, "De otros", "cuerpo")
        slug, ajena_id = canal.slug, ajena.id
        async with AsyncClient(transport=ASGITransport(app=self._app(db_session, ajeno)), base_url="http://t") as c:
            assert (await c.get(f"{self.BASE}/canales")).json() == []
            crear = await c.post(f"{self.BASE}/tareas", json={"canal": slug, "titulo": "Me meto"})
            assert (crear.status_code, crear.json()["detail"]["codigo"]) == (403, "no_miembro")
            assert (await c.get(f"{self.BASE}/tareas/{ajena_id}")).status_code == 403
            publicar = await c.post(f"{self.BASE}/tareas/{ajena_id}/publicar", json={"mensaje": "hola"})
            assert publicar.status_code == 403
        assert len(await board.posts_of(db_session, ajena_id)) == 1

    async def test_un_agente_no_publica_en_una_tarea_que_no_tiene_asignada(self, db_session, nodo, admin) -> None:
        miembro, asignado, _ajeno, canal = await self._escenario(db_session, nodo, admin)
        tarea = await _tarea(db_session, canal, "De otro")
        await board_assigner.assign(db_session, tarea, asignado)
        await db_session.commit()
        tarea_id = tarea.id
        async with AsyncClient(transport=ASGITransport(app=self._app(db_session, miembro)), base_url="http://t") as c:
            for accion, cuerpo in (
                ("publicar", {"mensaje": "hola"}),
                ("bloquear", {"motivo": "porque"}),
                ("entregar", {"resultado": "listo"}),
            ):
                respuesta = await c.post(f"{self.BASE}/tareas/{tarea_id}/{accion}", json=cuerpo)
                assert (respuesta.status_code, respuesta.json()["detail"]["codigo"]) == (403, "no_asignada"), accion
        assert (await _recargar(db_session, tarea)).status == "assigned"
        assert len(await board.posts_of(db_session, tarea_id)) == 2

    async def test_el_agente_asignado_necesita_un_intento_vivo(self, db_session, nodo, admin) -> None:
        _miembro, asignado, ajeno, canal = await self._escenario(db_session, nodo, admin)
        tarea = await _tarea(db_session, canal, "Suya")
        caducada = await _tarea(db_session, canal, "Caducada")
        for suya in (tarea, caducada):
            await board_assigner.assign(db_session, suya, asignado)
        await db_session.commit()
        tarea_id, caducada_id = tarea.id, caducada.id
        intento = await _intento_vivo(db_session, tarea)
        vencido = await _intento_vivo(db_session, caducada)
        vencido.lease_expires_at = utcnow() - timedelta(minutes=1)
        ajena = Task(agent_id=ajeno.id, prompt="ajena", status="running")
        db_session.add(ajena)
        await db_session.flush()
        prestado = TaskExecutionAttempt(
            task_id=ajena.id, execution_id="exec-ajena", state="running", lease_generation=1
        )
        db_session.add(prestado)
        await db_session.commit()

        async with AsyncClient(transport=ASGITransport(app=self._app(db_session, asignado)), base_url="http://t") as c:
            rechazos = (
                ("sin cabeceras", tarea_id, {}),
                ("de otra generación", tarea_id, _cabeceras(intento, generacion=intento.lease_generation + 1)),
                ("prestado de otro agente", tarea_id, _cabeceras(prestado)),
                ("con la concesión vencida", caducada_id, _cabeceras(vencido)),
            )
            for nombre, objetivo, cabeceras in rechazos:
                respuesta = await c.post(
                    f"{self.BASE}/tareas/{objetivo}/publicar", json={"mensaje": "avance"}, headers=cabeceras
                )
                assert (
                    respuesta.status_code,
                    respuesta.json()["detail"]["codigo"],
                ) == (403, "intento_no_vigente"), nombre
        for suya in (tarea, caducada):
            assert (await _recargar(db_session, suya)).status == "assigned"
            assert [p.kind for p in await board.posts_of(db_session, suya.id)] == ["report", "system"]

    async def test_con_un_intento_vivo_el_asignado_avanza_bloquea_y_entrega(self, db_session, nodo, admin) -> None:
        _miembro, asignado, _ajeno, canal = await self._escenario(db_session, nodo, admin)
        directa = await _tarea(db_session, canal, "Directa")
        tropezada = await _tarea(db_session, canal, "Con tropiezo")
        for tarea in (directa, tropezada):
            await board_assigner.assign(db_session, tarea, asignado)
        await db_session.commit()
        directa_id, tropezada_id = directa.id, tropezada.id
        directo = await _intento_vivo(db_session, directa)
        tropezado = await _intento_vivo(db_session, tropezada)
        slug = canal.slug
        cabeceras_directo, cabeceras_tropezado = _cabeceras(directo), _cabeceras(tropezado)

        async with AsyncClient(transport=ASGITransport(app=self._app(db_session, asignado)), base_url="http://t") as c:
            avance = await c.post(
                f"{self.BASE}/tareas/{directa_id}/publicar",
                json={"mensaje": "  Voy por la mitad  "},
                headers=cabeceras_directo,
            )
            assert (avance.status_code, avance.json()["estado"]) == (201, "assigned")
            hilo = (await c.get(f"{self.BASE}/tareas/{directa_id}")).json()
            assert [p["kind"] for p in hilo["posts"]] == ["report", "system", "update"]
            assert (hilo["posts"][-1]["body"], hilo["posts"][-1]["author_type"]) == ("Voy por la mitad", "agent")

            bloqueo = await c.post(
                f"{self.BASE}/tareas/{tropezada_id}/bloquear",
                json={"motivo": "Falta acceso al servidor"},
                headers=cabeceras_tropezado,
            )
            assert (bloqueo.status_code, bloqueo.json()["estado"]) == (200, "blocked")
            tarde = await c.post(
                f"{self.BASE}/tareas/{tropezada_id}/entregar",
                json={"resultado": "listo"},
                headers=cabeceras_tropezado,
            )
            assert (tarde.status_code, tarde.json()["detail"]["codigo"]) == (409, "estado_invalido")

            entrega = await c.post(
                f"{self.BASE}/tareas/{directa_id}/entregar",
                json={"resultado": "  Resuelto: era el disco  "},
                headers=cabeceras_directo,
            )
            assert (entrega.status_code, entrega.json()["estado"]) == (200, "done")

            pendientes = (await c.get(f"{self.BASE}/tareas", params={"canal": slug})).json()
            assert [t["number"] for t in pendientes["tareas"]] == [2]
            hechas = (await c.get(f"{self.BASE}/tareas", params={"canal": slug, "estado": "done"})).json()
            assert [t["number"] for t in hechas["tareas"]] == [1]

        directa = await _recargar(db_session, directa)
        assert (directa.status, directa.result) == ("done", "Resuelto: era el disco")
        assert [p.kind for p in await board.posts_of(db_session, directa_id)] == [
            "report",
            "system",
            "update",
            "result",
        ]
        assert "board.task.complete" in await _acciones_de_auditoria(db_session, directa_id)
        assert (await _recargar(db_session, tropezada)).blocked_reason == "Falta acceso al servidor"

    async def test_un_miembro_crea_y_lista_por_el_api_interna(self, db_session, nodo, admin) -> None:
        miembro, _asignado, _ajeno, canal = await self._escenario(db_session, nodo, admin)
        base = await _tarea(db_session, canal, "Base")
        slug, miembro_id = canal.slug, miembro.id
        async with AsyncClient(transport=ASGITransport(app=self._app(db_session, miembro)), base_url="http://t") as c:
            creada = await c.post(
                f"{self.BASE}/tareas",
                json={
                    "canal": slug,
                    "titulo": "Delegada",
                    "descripcion": "hazlo",
                    "prioridad": 1,
                    "depende_de": ["#1"],
                },
            )
            assert creada.status_code == 201, creada.text
            cuerpo = creada.json()
            assert (cuerpo["number"], cuerpo["status"], cuerpo["waiting_for"]) == (2, "ready", [1])
            assert cuerpo["created_by_agent_id"] == miembro_id
            canales = (await c.get(f"{self.BASE}/canales")).json()
            assert [x["slug"] for x in canales] == [slug]
            listado = (await c.get(f"{self.BASE}/tareas", params={"canal": slug})).json()
            assert [t["number"] for t in listado["tareas"]] == [2, 1]
            detalle = (await c.get(f"{self.BASE}/tareas/{cuerpo['id']}")).json()
            assert detalle["depends_on"] == [1]
            assert [p["kind"] for p in detalle["posts"]] == ["report"]
            por_numero = await c.get(f"{self.BASE}/tareas", params={"canal": slug, "numero": 2})
            assert [t["id"] for t in por_numero.json()["tareas"]] == [cuerpo["id"]]
            terminadas = await c.get(f"{self.BASE}/tareas", params={"canal": slug, "estado": "done"})
            assert terminadas.json()["tareas"] == []
        assert base.number == 1

    async def test_listar_con_un_canal_inexistente_o_ajeno_no_da_un_500(self, db_session, nodo, admin) -> None:
        miembro, _asignado, _ajeno, canal = await self._escenario(db_session, nodo, admin)
        await _tarea(db_session, canal, "Base")
        slug = canal.slug
        otro_slug = (await _canal(db_session, admin, [], nombre="Ajeno")).slug
        rechazos = (
            ("no-existe", 404, "canal_inexistente"),
            ("Batería Tablero", 404, "canal_inexistente"),
            (otro_slug, 403, "no_miembro"),
        )
        async with AsyncClient(transport=ASGITransport(app=self._app(db_session, miembro)), base_url="http://t") as c:
            for referencia, estado, codigo in rechazos:
                respuesta = await c.get(f"{self.BASE}/tareas", params={"canal": referencia, "numero": 1})
                assert (respuesta.status_code, respuesta.json()["detail"]["codigo"]) == (estado, codigo), referencia
            valida = await c.get(f"{self.BASE}/tareas", params={"canal": slug, "numero": 1})
            assert [t["number"] for t in valida.json()["tareas"]] == [1]

    async def test_las_tareas_se_pueden_indicar_por_numero(self, db_session, nodo, admin) -> None:
        miembro, _asignado, _ajeno, canal = await self._escenario(db_session, nodo, admin)
        otro = await _canal(db_session, admin, [miembro], nombre="Otro")
        base = await _tarea(db_session, canal, "Base")
        ajena = await _tarea(db_session, otro, "Ajena")
        slug, base_id, ajena_id = canal.slug, base.id, ajena.id
        async with AsyncClient(transport=ASGITransport(app=self._app(db_session, miembro)), base_url="http://t") as c:
            for referencia in ("#1", "1", base_id):
                creada = await c.post(
                    f"{self.BASE}/tareas",
                    json={"canal": slug, "titulo": f"Depende de {referencia}", "depende_de": [referencia]},
                )
                assert creada.status_code == 201, (referencia, creada.text)
                cuerpo = creada.json()
                assert (cuerpo["depends_on"], cuerpo["waiting_for"]) == ([1], [1]), referencia

            rechazos = (
                ("#9", 404, "tarea_inexistente"),
                ("nada", 404, "tarea_inexistente"),
                (ajena_id, 422, "dependencia_invalida"),
            )
            for referencia, estado, codigo in rechazos:
                respuesta = await c.post(
                    f"{self.BASE}/tareas",
                    json={"canal": slug, "titulo": "Rota", "depende_de": [referencia]},
                )
                assert (respuesta.status_code, respuesta.json()["detail"]["codigo"]) == (estado, codigo), referencia

            for referencia, numero, depende in (("2", 2, [1]), ("%232", 2, [1]), (base_id, 1, [])):
                detalle = await c.get(f"{self.BASE}/tareas/{referencia}")
                assert detalle.status_code == 200, referencia
                assert (detalle.json()["number"], detalle.json()["depends_on"]) == (numero, depende), referencia
            for referencia in ("999", "nada"):
                assert (await c.get(f"{self.BASE}/tareas/{referencia}")).status_code == 404, referencia

    async def test_crear_con_un_canal_ajeno_o_inexistente_se_rechaza(self, db_session, nodo, admin) -> None:
        miembro, _asignado, _ajeno, _ = await self._escenario(db_session, nodo, admin)
        otro = await _canal(db_session, admin, [], nombre="Ajeno")
        otro_slug = otro.slug
        async with AsyncClient(transport=ASGITransport(app=self._app(db_session, miembro)), base_url="http://t") as c:
            respuestas = [
                await c.post(f"{self.BASE}/tareas", json={"canal": referencia, "titulo": "x"})
                for referencia in (otro_slug, "no-existe", str(uuid.uuid4()))
            ]
            assert [r.status_code for r in respuestas] == [403, 404, 404]
            assert respuestas[0].json()["detail"]["codigo"] == "no_miembro"
            sin_cuerpo = await c.post(f"{self.BASE}/tareas", json={})
            assert sin_cuerpo.status_code == 422


class TestApiDeControlDelOperador:
    BASE = "/api/internal/control/board"
    RUTAS = (
        ("get", "/channels"),
        ("get", "/tasks"),
        ("post", "/channels"),
        ("put", f"/channels/{uuid.uuid4()}/agents"),
        ("post", f"/tasks/{uuid.uuid4()}/cancel"),
        ("post", f"/tasks/{uuid.uuid4()}/requeue"),
    )

    def _app(self, db, agente_id: str | None = None, *, con_alcance: bool = True) -> FastAPI:
        app = FastAPI()
        app.include_router(board_control.control_router, prefix="/api")

        async def _sesion() -> AsyncIterator:
            yield db

        async def _agente() -> Agent:
            return await db.get(Agent, agente_id)

        app.dependency_overrides[get_db_session] = _sesion
        if agente_id is not None:
            dependencia = (
                board_control._get_control_agent if con_alcance else internal_control._load_internal_system_agent
            )
            app.dependency_overrides[dependencia] = _agente
        return app

    async def test_hace_falta_un_agente_de_sistema_con_alcance_de_operador(self, db_session, nodo) -> None:
        normal = await _agente(db_session, nodo, "Agente Normal")
        sin_alcance = await _agente(db_session, nodo, "Sistema Sin Alcance")
        sin_alcance.is_system_agent = True
        await db_session.commit()
        rechazos = (
            (None, 401, "Missing agent credentials"),
            (normal.id, 403, "System agent access required"),
            (sin_alcance.id, 403, "Operator scope required"),
        )
        for agente_id, estado, detalle in rechazos:
            app = self._app(db_session, agente_id, con_alcance=False)
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
                for metodo, camino in self.RUTAS:
                    cuerpo = {} if metodo == "get" else {"json": {}}
                    respuesta = await getattr(c, metodo)(f"{self.BASE}{camino}", **cuerpo)
                    assert (respuesta.status_code, respuesta.json()["detail"]) == (estado, detalle), camino

    async def test_el_operador_administra_canales_y_tareas_y_queda_registro(
        self, db_engine, db_session, nodo, admin
    ) -> None:
        operador = await _agente(db_session, nodo, "Operador")
        uno = await _agente(db_session, nodo, "Agente Uno")
        dos = await _agente(db_session, nodo, "Agente Dos")
        admin_id, uno_id, dos_id, operador_id = admin.id, uno.id, dos.id, operador.id
        async with AsyncClient(
            transport=ASGITransport(app=self._app(db_session, operador_id)), base_url="http://t"
        ) as c:
            creado = await c.post(
                f"{self.BASE}/channels",
                json={"name": "Operaciones", "agent_ids": [uno_id], "user_ids": [admin_id]},
            )
            assert creado.status_code == 201, creado.text
            canal = creado.json()
            canal_id = canal["id"]
            assert (canal["slug"], canal["agent_ids"], canal["user_ids"]) == ("operaciones", [uno_id], [admin_id])
            assert board.BOARD_TOOLSET in uno.enabled_toolsets
            listados = (await c.get(f"{self.BASE}/channels")).json()
            assert [x["slug"] for x in listados] == ["operaciones"]

            primera = await _tarea(db_session, await board.get_channel(db_session, canal_id), "Primera")
            segunda = await _tarea(db_session, await board.get_channel(db_session, canal_id), "Segunda")
            primera_id, segunda_id = primera.id, segunda.id
            await board_assigner.assign(db_session, primera, uno)
            await db_session.commit()

            todo = (await c.get(f"{self.BASE}/tasks")).json()
            assert (todo["total"], [t["number"] for t in todo["tareas"]]) == (2, [2, 1])
            en_curso = (await c.get(f"{self.BASE}/tasks", params={"channel_id": canal_id, "estado": "assigned"})).json()
            assert (en_curso["total"], [t["id"] for t in en_curso["tareas"]]) == (1, [primera_id])

            cancelada = await c.post(f"{self.BASE}/tasks/{primera_id}/cancel")
            assert (cancelada.status_code, cancelada.json()["status"]) == (200, "cancelled")
            repetida = await c.post(f"{self.BASE}/tasks/{primera_id}/cancel")
            assert (repetida.status_code, repetida.json()["detail"]["codigo"]) == (409, "estado_invalido")
            fantasma = await c.post(f"{self.BASE}/tasks/{uuid.uuid4()}/cancel")
            assert (fantasma.status_code, fantasma.json()["detail"]["codigo"]) == (404, "tarea_inexistente")

            await _deshacer(db_session, segunda)
            segunda.status = "failed"
            await db_session.commit()
            a_lista = await c.post(f"{self.BASE}/tasks/{segunda_id}/requeue")
            assert (a_lista.status_code, a_lista.json()["status"], a_lista.json()["attempt_count"]) == (
                200,
                "ready",
                0,
            )
            assert (await c.post(f"{self.BASE}/tasks/{segunda_id}/requeue")).status_code == 409

            miembros = await c.put(f"{self.BASE}/channels/{canal_id}/agents", json={"ids": [dos_id]})
            assert (miembros.status_code, miembros.json()["agent_ids"]) == (200, [dos_id])
            desconocido = await c.put(f"{self.BASE}/channels/{canal_id}/agents", json={"ids": [str(uuid.uuid4())]})
            assert desconocido.status_code == 422
            sin_canal = await c.put(f"{self.BASE}/channels/{uuid.uuid4()}/agents", json={"ids": []})
            assert (sin_canal.status_code, sin_canal.json()["detail"]["codigo"]) == (404, "canal_inexistente")
            repetido = await c.post(f"{self.BASE}/channels", json={"name": "Otro", "slug": "operaciones"})
            assert (repetido.status_code, repetido.json()["detail"]["codigo"]) == (409, "slug_en_uso")

        await _deshacer(db_session, uno, dos, operador)
        assert board.BOARD_TOOLSET not in uno.enabled_toolsets
        assert board.BOARD_TOOLSET in dos.enabled_toolsets
        assert await board.channel_agent_ids(db_session, canal_id) == [dos_id]

        async with _fabrica(db_engine)() as session:
            eventos = await session.scalars(
                select(ActivityLog.event_type)
                .where(ActivityLog.agent_id == operador_id)
                .order_by(ActivityLog.created_at)
            )
            assert list(eventos) == [
                "hq_control.board.channel_created",
                "hq_control.board.task_cancelled",
                "hq_control.board.task_requeued",
                "hq_control.board.channel_agents_set",
            ]
            filas = await session.execute(
                select(AuditLog.action, AuditLog.details, AuditLog.actor_role).where(AuditLog.target_id == canal_id)
            )
            auditoria = {(accion, rol): detalles.get("agent_id") for accion, detalles, rol in filas.all()}
        assert auditoria[("board.channel.create", "agent")] == operador_id
        assert auditoria[("board.channel.agents", "agent")] == operador_id


class TestDependenciasPorNumeroEnRest:
    async def test_la_api_rest_acepta_numeros_o_ids_y_rechaza_lo_ajeno(self, db_session, nodo, admin) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente])
        otro = await _canal(db_session, admin, [], nombre="Otro")
        base = await _tarea(db_session, canal, "Base")
        ajena = await _tarea(db_session, otro, "Ajena")
        canal_id, base_id, ajena_id = canal.id, base.id, ajena.id
        async with AsyncClient(transport=ASGITransport(app=_app(db_session, admin)), base_url="http://t") as c:
            for referencia in ("#1", "1", base_id):
                creada = await c.post(
                    f"/api/board/channels/{canal_id}/tasks",
                    json={"title": f"Depende de {referencia}", "depends_on": [referencia]},
                )
                assert creada.status_code == 201, (referencia, creada.text)
                cuerpo = creada.json()
                assert (cuerpo["depends_on"], cuerpo["waiting_for"], cuerpo["status"]) == ([1], [1], "ready")
            rechazos = (("#9", "dependencia_invalida"), (ajena_id, "dependencia_invalida"))
            for referencia, codigo in rechazos:
                respuesta = await c.post(
                    f"/api/board/channels/{canal_id}/tasks",
                    json={"title": "Rota", "depends_on": [referencia]},
                )
                assert (respuesta.status_code, respuesta.json()["detail"]["codigo"]) == (422, codigo), referencia
                await _deshacer(db_session, admin, agente)
        assert await board.open_task_count(db_session, canal_id) == 4


class TestCableadoDelAsignador:
    async def test_al_crear_ejecuciones_despierta_al_despachador_sin_fallar(
        self, db_engine, db_session, nodo, admin, caplog
    ) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        canal = await _canal(db_session, admin, [agente])
        tarea = await _tarea(db_session, canal, "Cableada")
        with patch("hermeshq.services.agent_supervisor.get_settings", return_value=settings_with()):
            supervisor = make_supervisor(_fabrica(db_engine))
        asignador = board_assigner.crear_asignador(
            _fabrica(db_engine), None, supervisor, interval_seconds=60, max_attempts=3, max_per_tick=4
        )
        supervisor.wake_dispatcher()
        supervisor._dispatch_wakeup.clear()
        with caplog.at_level(logging.ERROR, logger="hermeshq.services.board_assigner"):
            asignador.start()
            try:
                await wait_until(lambda: supervisor._dispatch_wakeup.is_set())
            finally:
                await asignador.stop()
        assert "falló en este ciclo" not in caplog.text
        assert (await _recargar(db_session, tarea)).status == "assigned"


def _app(db, usuario: User) -> FastAPI:
    app = FastAPI()
    app.include_router(board_router.router, prefix="/api")

    async def _sesion() -> AsyncIterator:
        yield db

    app.dependency_overrides[get_db_session] = _sesion
    app.dependency_overrides[get_current_user] = lambda: usuario
    if usuario.role == "admin":
        app.dependency_overrides[require_admin] = lambda: usuario
    return app


class TestRest:
    async def test_ciclo_completo_por_la_api(self, db_session, nodo, admin) -> None:
        agente = await _agente(db_session, nodo, "Agente Uno")
        miembro = await _usuario(db_session, "mia")
        agente_id, miembro_id = agente.id, miembro.id
        async with AsyncClient(transport=ASGITransport(app=_app(db_session, admin)), base_url="http://t") as c:
            creado = await c.post(
                "/api/board/channels",
                json={"name": "Operaciones", "agent_ids": [agente_id], "user_ids": [miembro_id]},
            )
            assert creado.status_code == 201, creado.text
            canal = creado.json()
            assert canal["slug"] == "operaciones"
            assert canal["agent_ids"] == [agente_id] and canal["open_tasks"] == 0

            repetido = await c.post("/api/board/channels", json={"name": "Otro", "slug": "operaciones"})
            assert repetido.status_code == 409
            invalido = await c.post("/api/board/channels", json={"name": " "})
            assert invalido.status_code == 422
            await _deshacer(db_session, admin, agente, miembro)

            canal_inexistente = await c.post("/api/board/channels/x/tasks", json={"title": "x"})
            assert canal_inexistente.status_code == 404
            await _deshacer(db_session, admin)
            sin_titulo = await c.post(f"/api/board/channels/{canal['id']}/tasks", json={"title": " "})
            assert sin_titulo.status_code == 422
            await _deshacer(db_session, admin)
            primera = await c.post(
                f"/api/board/channels/{canal['id']}/tasks",
                json={"title": "Primera", "body": "Revisar el servidor", "labels": ["red"]},
            )
            assert primera.status_code == 201, primera.text
            t1 = primera.json()
            assert (t1["number"], t1["status"], t1["labels"]) == (1, "ready", ["red"])
            t1_orm = await board.get_task(db_session, t1["id"])

            await c.post(f"/api/board/channels/{canal['id']}/tasks", json={"title": "Segunda"})
            lista = await c.get(f"/api/board/channels/{canal['id']}/tasks", params={"estado": "ready"})
            assert lista.json()["total"] == 2
            assert [t["number"] for t in lista.json()["items"]] == [2, 1]

            detalle = await c.get(f"/api/board/tasks/{t1['id']}")
            assert detalle.status_code == 200
            assert [p["kind"] for p in detalle.json()["posts"]] == ["report"]
            assert detalle.json()["depends_on"] == [] and detalle.json()["waiting_for"] == []

            editada = await c.patch(f"/api/board/tasks/{t1['id']}", json={"title": "Primera editada", "priority": 1})
            assert (editada.status_code, editada.json()["title"], editada.json()["priority"]) == (
                200,
                "Primera editada",
                1,
            )

            comentario = await c.post(f"/api/board/tasks/{t1['id']}/posts", json={"body": "  Ojo con el disco  "})
            assert comentario.status_code == 201
            assert (comentario.json()["author_type"], comentario.json()["author_name"]) == ("user", "Admin")

            vacio = await c.post(f"/api/board/tasks/{t1['id']}/posts", json={"body": "   "})
            assert vacio.status_code == 422
            await _deshacer(db_session, admin, miembro)

            agentes = await c.get(f"/api/board/channels/{canal['id']}/agents")
            assert [a["id"] for a in agentes.json()] == [agente_id]
            usuarios = await c.get(f"/api/board/channels/{canal['id']}/users")
            assert [u["id"] for u in usuarios.json()] == [miembro_id]

        await db_session.refresh(miembro)
        async with AsyncClient(transport=ASGITransport(app=_app(db_session, miembro)), base_url="http://t") as c:
            assert (await c.get("/api/board/channels")).status_code == 200
            prohibido = await c.post("/api/board/channels", json={"name": "No puedo"})
            assert prohibido.status_code == 403
            miembros = await c.put(f"/api/board/channels/{canal['id']}/agents", json={"ids": []})
            assert miembros.status_code == 403
            cancelada = await c.post(f"/api/board/tasks/{t1['id']}/cancel")
            assert cancelada.status_code == 403

        await _deshacer(db_session, miembro, t1_orm)
        ajeno = await _usuario(db_session, "ajeno")
        async with AsyncClient(transport=ASGITransport(app=_app(db_session, ajeno)), base_url="http://t") as c:
            assert (await c.get("/api/board/channels")).json() == []
            assert (await c.get(f"/api/board/channels/{canal['id']}")).status_code == 404
            assert (await c.get(f"/api/board/tasks/{t1['id']}")).status_code == 404
            assert (await c.post(f"/api/board/tasks/{t1['id']}/posts", json={"body": "hola"})).status_code == 404
            assert (await c.post(f"/api/board/channels/{canal['id']}/tasks", json={"title": "Mía"})).status_code == 404
