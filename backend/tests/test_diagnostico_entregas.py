import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from conftest import requires_database
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from hermeshq.models.agent import Agent
from hermeshq.models.agent_assignment import AgentAssignment
from hermeshq.models.bot_channel import BotChannel
from hermeshq.models.node import Node
from hermeshq.models.public_chat import DeliveryTrace, PublicChatApiKey, PublicChatNotification
from hermeshq.models.scheduled_task import ScheduledTask
from hermeshq.models.secret import Secret
from hermeshq.models.task import Task
from hermeshq.models.user import User
from hermeshq.routers.agents_runtime import get_deliveries, get_diagnostics
from hermeshq.routers.public_chat import acknowledge_notification, list_notifications, report_delivery
from hermeshq.routers.scheduled_tasks import schedule_activity
from hermeshq.routers.tasks import create_task, task_deliveries
from hermeshq.schemas.delivery import DeliveryReceipt
from hermeshq.schemas.task import TaskCreate
from hermeshq.services.agent_diagnostics import MODEL_PROMPT, record_check
from hermeshq.services.public_chat_service import SimpleRateLimiter
from hermeshq.services.schedule_notifications import enqueue_schedule_notification, purge_old_notifications

pytestmark = [pytest.mark.integration, requires_database]


async def setup(db):
    admin = User(username="admin", display_name="Administrador", password_hash="unused", role="admin")
    user = User(username="ana", display_name="Ana", password_hash="unused", role="user")
    node = Node(name="local", hostname="localhost")
    db.add_all([admin, user, node])
    await db.flush()
    agent = Agent(
        node_id=node.id,
        name="Uno",
        slug="uno",
        workspace_path="work/uno",
        runtime_type="pi",
        pi_config={"tools": ["read", "edit"]},
        status="running",
        model="modelo",
        api_key_ref="privada",
    )
    db.add(agent)
    await db.flush()
    db.add(AgentAssignment(user_id=user.id, agent_id=agent.id))
    await db.commit()
    return admin, user, agent


def request_for(key=None):
    state = SimpleNamespace(
        supervisor=SimpleNamespace(runtimes={"pi": SimpleNamespace(available=True)}, submit_task=AsyncMock()),
        permission_enforcer=SimpleNamespace(get_policy=AsyncMock(return_value=None)),
        public_chat_service=SimpleNamespace(
            validate_api_key=AsyncMock(return_value=key),
            notification_limiter=SimpleRateLimiter(max_requests=100, window_seconds=60),
        ),
    )
    return SimpleNamespace(headers={"x-bot-channel": "operaciones"} if key else {}, app=SimpleNamespace(state=state))


class TestDiagnostico:
    async def test_prueba_real_exige_resultado_correcto_y_detecta_cambios(self, db_session):
        db = db_session
        admin, user, agent = await setup(db)
        request = request_for()

        async def checks(who=admin):
            report = await get_diagnostics(agent.id, request, who, db)
            assert report.toolsets == ["read", "edit"]
            assert "privada" not in report.model_dump_json()
            return {item.area: item for item in report.checks}

        assert (await checks())["credential"].reason == "key_missing"
        db.add(Secret(name="privada", value_enc=b"unused"))
        await db.commit()
        payload = TaskCreate(agent_id=agent.id, prompt=MODEL_PROMPT, metadata={"model_check": True})
        with pytest.raises(HTTPException, match="Administrator"):
            await create_task(payload, request, user, db)
        run = await create_task(payload, request, admin, db)
        assert (await checks())["model"].status == "pending"
        task = await db.get(Task, run.id)
        task.status = "completed"
        task.completed_at = datetime.now(UTC)
        task.response = "Modelo no disponible"
        task.tool_calls = [{"name": "read", "payload": {"path": "privada"}}]
        await db.commit()
        assert (await checks())["model"].status == "problem"
        task.response = "MODEL_OK"
        await db.commit()
        result = await checks()
        assert result["model"].status == "ok" and result["model"].task_id == task.id
        assert result["credential"].status == "configured"
        assert (await checks(user))["model"].status == "unknown"
        assert (await get_diagnostics(agent.id, request, user, db)).observed == []
        agent.model = "otro"
        await db.commit()
        assert (await checks())["model"].status == "stale"

    async def test_integracion_conserva_alcance_sin_mostrar_configuracion(self, db_session, monkeypatch):
        db = db_session
        admin, _, agent = await setup(db)
        package = {"slug": "voice-local", "name": "Voz", "version": "1"}
        monkeypatch.setattr("hermeshq.services.agent_diagnostics.list_managed_integrations", lambda enabled: [package])
        agent.integration_configs = {"voice-local": {"tts_voice": "voz-privada"}}
        await record_check(db, agent, package, "dependencies", "ok")
        report = await get_diagnostics(agent.id, request_for(), admin, db)
        assert "voz-privada" not in report.model_dump_json()
        check = next(c for c in report.checks if c.area == "integration")
        assert check.scope == "dependencies" and check.checked_at and check.status == "ok"
        agent.integration_configs = {"voice-local": {"tts_voice": "otra"}}
        await db.commit()
        report = await get_diagnostics(agent.id, request_for(), admin, db)
        assert next(c for c in report.checks if c.area == "integration").status == "stale"


async def prepare_delivery(db):
    admin, user, agent = await setup(db)
    channel = BotChannel(slug="operaciones", display_name="Operaciones")
    schedule = ScheduledTask(
        name="Parte",
        agent_id=agent.id,
        owner_user_id=admin.id,
        cron_expression="0 8 * * *",
        prompt="Resumen",
        notify_public_chat=True,
    )
    db.add_all([channel, schedule])
    await db.flush()
    key = PublicChatApiKey(
        label="Destino original",
        key_prefix="test",
        key_hash="test",
        agent_id=agent.id,
        bound_user_id=admin.id,
        bot_channel_id=channel.id,
    )
    task = Task(
        agent_id=agent.id,
        prompt="Resumen",
        created_by_user_id=admin.id,
        status="completed",
        metadata_json={"scheduled": True, "scheduled_task_id": schedule.id},
    )
    db.add_all([task, key])
    await db.flush()
    assert await enqueue_schedule_notification(db, task, success=True, summary="Mensaje confidencial") == 1
    await db.commit()
    notice = await db.scalar(select(PublicChatNotification))
    return admin, user, agent, schedule, key, task, notice


class TestEntregas:
    async def test_ciclo_y_retencion_sin_confundir_recogida_con_lectura(self, db_session):
        db = db_session
        admin, user, agent, schedule, key, task, notice = await prepare_delivery(db)
        request = request_for(key)

        async def entry():
            item = (await task_deliveries(task.id, admin, db))[0]
            assert item.destination == "Operaciones · Destino original"
            assert "confidencial" not in item.model_dump_json()
            return item

        assert (await entry()).stage == "pending"
        initial = await get_diagnostics(agent.id, request, admin, db)
        assert next(c for c in initial.checks if c.area == "bridge").reason == "poll_missing"
        assert (await list_notifications(request, 20, "test", db))[0].id == notice.id
        polled = await get_diagnostics(agent.id, request, admin, db)
        assert next(c for c in polled.checks if c.area == "bridge").reason == "poll_recent"
        scoped = await get_diagnostics(agent.id, request, user, db)
        assert all(c.area != "bridge" for c in scoped.checks)
        assert (await entry()).stage == "pending"
        await acknowledge_notification(notice.id, request, "test", db)
        assert (await entry()).stage == "ack"
        assert not await list_notifications(request, 20, "test", db)
        key.label = "Otro"
        await db.commit()
        for stage in ("sent", "received", "read"):
            await report_delivery(notice.id, DeliveryReceipt(stage=stage), request, "test", db)
            assert (await entry()).stage == stage
        first = await entry()
        for stage in ("read", "failed", "sent"):
            await report_delivery(notice.id, DeliveryReceipt(stage=stage), request, "test", db)
        assert await entry() == first
        assert not await get_deliveries(agent.id, 0, 10, user, db)
        with pytest.raises(HTTPException, match="Access denied"):
            await task_deliveries(task.id, user, db)
        notice.created_at = datetime.now(UTC) - timedelta(days=8)
        await db.flush()
        await purge_old_notifications(db, key.id)
        await db.commit()
        assert not await db.scalar(select(PublicChatNotification))
        assert (await schedule_activity(schedule.id, admin, db))["runs"][0]["deliveries"] == [first]
        assert await entry() == first

    async def test_concurrencia_y_avisos_fuera_de_orden(self, db_session):
        db = db_session
        admin, _, _, _, key, task, notice = await prepare_delivery(db)
        maker = async_sessionmaker(db.bind, expire_on_commit=False)

        async def receive(stage):
            async with maker() as session:
                await report_delivery(notice.id, DeliveryReceipt(stage=stage), request_for(key), "test", session)

        await asyncio.gather(receive("read"), receive("sent"), receive("received"), receive("sent"))
        trace = (await task_deliveries(task.id, admin, db))[0]
        assert trace.stage == "read" and set(trace.events) == {"read", "sent", "received"}

    async def test_vencimiento_fallo_y_destino_ausente(self, db_session):
        db = db_session
        admin, _, agent, _, key, task, notice = await prepare_delivery(db)
        trace = await db.get(DeliveryTrace, notice.id)
        trace.created_at = datetime.now(UTC) - timedelta(hours=13)
        await db.commit()
        assert (await task_deliveries(task.id, admin, db))[0].stage == "expired"
        await acknowledge_notification(notice.id, request_for(key), "test", db)
        await report_delivery(
            notice.id, DeliveryReceipt(stage="failed", reason="rejected"), request_for(key), "test", db
        )
        failed = (await task_deliveries(task.id, admin, db))[0]
        assert failed.failure == "rejected" and failed.stage == "failed"
        assert set(failed.events) == {"ack", "failed"}
        assert notice.status == "failed"
        key.is_active = False
        await db.commit()
        assert not await enqueue_schedule_notification(db, task, success=True, summary="OK")
        await db.commit()
        history = await get_deliveries(agent.id, 0, 10, admin, db)
        assert [row.failure for row in history] == ["no_destination", "rejected"]
