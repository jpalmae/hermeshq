from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from conftest import requires_database
from fastapi import HTTPException
from sqlalchemy import func, select

from hermeshq.models.activity import ActivityLog
from hermeshq.models.agent import Agent
from hermeshq.models.node import Node
from hermeshq.models.public_chat import PublicChatApiKey, PublicChatNotification
from hermeshq.models.scheduled_task import ScheduledTask
from hermeshq.models.task import Task
from hermeshq.models.user import User
from hermeshq.routers.agents_crud import restore_agent
from hermeshq.routers.dashboard import task_analytics
from hermeshq.routers.internal_control import TelemetryTurnRequest, telemetry_turn
from hermeshq.routers.scheduled_tasks import (
    approve_scheduled_task,
    preview_schedule,
    schedule_activity,
    update_scheduled_task,
    update_scheduled_task_delivery,
)
from hermeshq.routers.tasks import list_tasks
from hermeshq.schemas.scheduled_task import ScheduledTaskApprove, ScheduledTaskDelivery, ScheduledTaskUpdate
from hermeshq.services.egress_policy import herramienta_cargada, permisos_efectivos


class TestHerramientas:
    def test_pi_consulta_sus_propias_herramientas(self):
        pi = SimpleNamespace(runtime_type="pi", pi_config={"tools": ["read", "bash"]}, runtime_profile="standard")
        assert herramienta_cargada(pi, "bash")
        assert not herramienta_cargada(pi, "edit")
        assert permisos_efectivos(pi, None)["toolsets"] == ["read", "bash"]


@pytest.mark.integration
@requires_database
class TestOperaciones:
    async def preparar(self, db):
        user = User(username="prueba", display_name="Operadora", password_hash="unused", role="admin")
        node = Node(name="local", hostname="localhost")
        db.add_all([user, node])
        await db.flush()
        agent = Agent(node_id=node.id, name="Uno", slug="uno", workspace_path="work/uno")
        db.add(agent)
        await db.commit()
        return user, agent

    async def test_restauracion_real_desde_archivados(self, db_session):
        user, agent = await self.preparar(db_session)
        agent.is_archived = True
        agent.archived_at = datetime.now(UTC)
        agent.archive_reason = "prueba"
        await db_session.commit()
        request = SimpleNamespace(client=None)
        result = await restore_agent(agent.id, request, user, db_session)
        assert result.status == "stopped" and not result.is_archived
        await db_session.refresh(agent)
        assert agent.archived_at is None and agent.archive_reason is None
        with pytest.raises(HTTPException) as conflict:
            await restore_agent(agent.id, request, user, db_session)
        assert conflict.value.status_code == 409

    async def test_resultados_sin_doble_conteo_y_telemetria_de_escritorio(self, db_session):
        db = db_session
        user, agent = await self.preparar(db)
        before = await task_analytics(14, user, db)
        assert before["totals"]["success_rate"] is None
        now = datetime.now(UTC)
        for status in ["completed"] * 9 + ["failed", "cancelled", "cancelled", "queued", "running"]:
            db.add(
                Task(
                    agent_id=agent.id,
                    prompt="igual",
                    status=status,
                    started_at=now - timedelta(seconds=20),
                    completed_at=now,
                )
            )
        await db.flush()
        partial = await db.scalar(select(Task).where(Task.status == "completed").limit(1))
        partial.metadata_json = {"resultado_incompleto": True, "end_reason": "max_iterations"}
        db.add(
            Task(
                agent_id=agent.id,
                prompt="igual",
                status="completed",
                started_at=now,
                completed_at=now,
                metadata_json={"source": "desktop", "platform": "hermeshq", "device_id": None},
            )
        )
        await db.commit()
        turn = TelemetryTurnRequest(user_message="igual", turn_id="turn-uno", platform="hermeshq")
        await telemetry_turn(None, turn, agent, db, None)
        turn.task_id = partial.id
        for _ in range(2):
            event = await telemetry_turn(None, turn, agent, db, None)
            assert event["task_id"] == partial.id
        assert (
            await db.scalar(select(func.count()).select_from(ActivityLog).where(ActivityLog.task_id == partial.id)) == 1
        )
        assert await db.scalar(select(func.count()).select_from(Task)) == 15
        assert len(await list_tasks(current_user=user, db=db)) == 14
        result = await task_analytics(14, user, db)
        assert result["totals"] == {
            "failed": 1,
            "total": 14,
            "evaluated": 10,
            "partial": 1,
            "cancelled": 2,
            "success_rate": 80,
        }
        assert result["completion_metrics"]["avg_seconds"] == 20
        turn.platform = "desktop"
        for _ in range(2):
            await telemetry_turn(None, turn, agent, db, None)
        assert len(await list_tasks(current_user=user, db=db)) == 15

    async def test_programacion_no_aprueba_otra_version_y_muestra_historial(self, db_session):
        db = db_session
        user, agent = await self.preparar(db)
        rule = ScheduledTask(
            agent_id=agent.id,
            owner_user_id=user.id,
            name="Resumen",
            prompt="Di hola",
            cron_expression="0 9 * * 1",
            timezone="Europe/Madrid",
            definition_version=2,
            output_format="JSON",
            approval_status="pending",
            enabled=False,
        )
        db.add(rule)
        await db.flush()
        db.add(
            Task(
                agent_id=agent.id,
                created_by_user_id=user.id,
                prompt=rule.prompt,
                status="completed",
                metadata_json={"scheduled_task_id": rule.id},
            )
        )
        await db.commit()
        dates = await preview_schedule(rule.cron_expression, rule.timezone, user)
        assert len(set(dates)) == 3 and all(dt.weekday() == 0 for dt in dates)
        info = await schedule_activity(rule.id, user, db)
        assert info["owner"] == user.username and not info["destinations"]
        assert info["runs"][0]["status"] == "completed" and not info["runs"][0]["notifications"]
        payload = ScheduledTaskApprove(
            prompt=rule.prompt,
            cron_expression=rule.cron_expression,
            timezone=rule.timezone,
            definition_version=rule.definition_version,
            output_format=rule.output_format,
            updated_at=rule.updated_at,
        )
        for changed in ({"timezone": "UTC"}, {"definition_version": 1}, {"output_format": "otro"}):
            with pytest.raises(HTTPException) as exc:
                await approve_scheduled_task(rule.id, payload.model_copy(update=changed), user, db)
            assert exc.value.status_code == 409
        assert (await approve_scheduled_task(rule.id, payload, user, db)).enabled

    async def test_avisos_distinguen_preferencia_pendiente_y_recogida(self, db_session):
        db = db_session
        user, agent = await self.preparar(db)
        rule = ScheduledTask(
            agent_id=agent.id, owner_user_id=user.id, name="Turno", prompt="Resumen", cron_expression="0 9 * * *"
        )
        db.add(rule)
        await db.commit()
        enable = ScheduledTaskUpdate(notify_public_chat=True)
        with pytest.raises(HTTPException) as missing:
            await update_scheduled_task(rule.id, enable, user, db)
        assert missing.value.status_code == 409
        for label in ("equipo", "personal"):
            db.add(
                PublicChatApiKey(
                    id=label, label=label, key_prefix=label, key_hash=label, agent_id=agent.id, bound_user_id=user.id
                )
            )
        await db.commit()
        await update_scheduled_task_delivery(rule.id, ScheduledTaskDelivery(delivery_key_id="personal"), user, db)
        await update_scheduled_task(rule.id, enable, user, db)
        info = await schedule_activity(rule.id, user, db)
        assert info["destinations"] == ["Chat · personal"] and not info["runs"]
        assert {c["id"] for c in info["choices"]} == {"personal", "equipo"}
        task = Task(
            agent_id=agent.id,
            prompt="Resumen",
            created_by_user_id=user.id,
            status="completed",
            metadata_json={"scheduled_task_id": rule.id, "scheduled_fire_at": datetime.now(UTC).isoformat()},
        )
        db.add(task)
        await db.flush()
        notice = PublicChatNotification(
            task_id=task.id,
            agent_id=agent.id,
            recipient_user_id=user.id,
            schedule_id=rule.id,
            api_key_id="personal",
            title="Turno",
            body="Resumen",
        )
        db.add(notice)
        await db.commit()
        run = (await schedule_activity(rule.id, user, db))["runs"][0]
        assert run["expected"] and run["notifications"][0]["status"] == "pending"
        assert run["notifications"][0]["received"] is None
        notice.status = "delivered"
        notice.delivered_at = datetime.now(UTC)
        await db.commit()
        run = (await schedule_activity(rule.id, user, db))["runs"][0]
        assert run["notifications"][0]["received"] == notice.delivered_at
