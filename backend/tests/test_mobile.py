import json
from base64 import urlsafe_b64encode
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import http_ece
import httpx
import pytest
from conftest import requires_database
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import HTTPException
from pydantic import ValidationError

from hermeshq.models.aprobacion import Aprobacion
from hermeshq.models.base import utcnow
from hermeshq.models.mobile import MobileDevice
from hermeshq.models.node import Node
from hermeshq.models.task import Task
from hermeshq.routers import aprobaciones, mobile, tasks
from hermeshq.schemas.task import TaskCreate
from hermeshq.services import mobile as notifications
from tests.test_board_db import _agente, _usuario


class TestQuietHours:
    @pytest.mark.parametrize(
        "start,end,hour,muted",
        [(22, 7, 2, True), (22, 7, 10, False), (9, 12, 14, True), (9, 12, 15, False), (0, 0, 10, False)],
    )
    def test_santiago_summer(self, start, end, hour, muted):
        assert (
            notifications.quiet(
                {"timezone": "America/Santiago", "start": start, "end": end}, datetime(2026, 1, 12, hour, tzinfo=UTC)
            )
            is muted
        )


@pytest.fixture
async def accounts(db_session):
    node = Node(name="mobile", hostname="mobile")
    db_session.add(node)
    await db_session.flush()
    alice = await _usuario(db_session, "alice", "admin")
    bob = await _usuario(db_session, "bob", "admin")
    agent = await _agente(db_session, node, "Hermes")
    await db_session.commit()
    return alice, bob, agent


@requires_database
@pytest.mark.integration
class TestMobile:
    async def test_unifiedpush_only_publishes_encrypted_events_to_the_internal_relay(self, db_session, accounts):
        alice, bob, _ = accounts
        key = ec.generate_private_key(ec.SECP256R1())
        public = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        secret = uuid4().bytes
        prefs = dict(
            binding=uuid4(),
            language="es",
            start=0,
            end=0,
            timezone="UTC",
            p256dh=urlsafe_b64encode(public).decode().rstrip("="),
            auth=urlsafe_b64encode(secret).decode().rstrip("="),
        )
        for invalid in ("ntfy:up123", "ntfy:up0123456789ab/path", "https://example.org/up0123456789ab"):
            with pytest.raises(ValidationError):
                mobile.Device(token=invalid, **prefs)
        payload = mobile.Device(token="ntfy:up0123456789ab", **prefs)
        await mobile.register(payload, alice, db_session)
        with pytest.raises(HTTPException) as err:
            await mobile.test_notification(payload.binding, bob, db_session)
        assert err.value.status_code == 404
        device = await db_session.get(MobileDevice, payload.token)
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200))) as client:
            client.post = AsyncMock(wraps=client.post)
            await notifications.publish_ntfy(client, device, "approval", "ref-1")
            url = client.post.call_args.args[0]
            ciphertext = client.post.call_args.kwargs["content"]
        assert url == "http://ntfy:8080/up0123456789ab?up=1"
        assert b"ref-1" not in ciphertext
        data = json.loads(http_ece.decrypt(ciphertext, private_key=key, auth_secret=secret, version="aes128gcm"))
        assert data["kind"] == "approval" and data["ref"] == "ref-1" and data["binding"] == str(payload.binding)
        assert "token" not in data and "auth" not in data and "p256dh" not in data

    async def test_retry_is_bound_to_request_and_account(self, db_session, accounts):
        alice, bob, agent = accounts
        submit = AsyncMock()
        request = SimpleNamespace(
            app=SimpleNamespace(state=SimpleNamespace(supervisor=SimpleNamespace(submit_task=submit)))
        )
        payload = TaskCreate(
            agent_id=agent.id,
            prompt="hello",
            metadata={
                "source": "mobile_app",
                "conversation": True,
                "message_id": str(uuid4()),
                "reply_to": "mobile_app",
            },
        )
        first = await tasks.create_task(payload, request, alice, db_session)
        assert (await tasks.create_task(payload, request, alice, db_session)).id == first.id
        submit.assert_awaited_once_with(first.id)
        assert (await tasks.create_task(payload, request, bob, db_session)).id != first.id
        payload.prompt = "changed"
        with pytest.raises(HTTPException) as err:
            await tasks.create_task(payload, request, alice, db_session)
        assert err.value.status_code == 409

    async def test_inbox_and_read_boundary(self, db_session, accounts):
        alice, bob, agent = accounts
        rows = []
        for i, (user, source) in enumerate(
            [(alice, "web"), (alice, "mobile_app"), (alice, "telegram"), (bob, "mobile_app")]
        ):
            task = Task(
                agent_id=agent.id,
                created_by_user_id=user.id,
                prompt="hello",
                response=f"reply {i}",
                status="completed",
                completed_at=utcnow() + timedelta(seconds=i),
                metadata_json={"conversation": True, "source": source},
            )
            db_session.add(task)
            rows.append(task)
        await db_session.commit()
        inbox = await mobile.inbox(alice, db_session)
        assert len(inbox) == 1 and inbox[0]["unread"] == 2 and inbox[0]["preview"] == "reply 1"
        assert [r.id for r in await tasks.list_tasks(agent.id, 50, 0, alice, db_session, True)] == [
            rows[1].id,
            rows[0].id,
        ]
        with pytest.raises(HTTPException) as err:
            await mobile.mark_read(rows[3].id, alice, db_session)
        assert err.value.status_code == 404
        for i in [0, 1, 0]:
            await mobile.mark_read(rows[i].id, alice, db_session)
        assert (await mobile.inbox(alice, db_session))[0]["unread"] == 0
        assert (await mobile.inbox(bob, db_session))[0]["unread"] == 1

    async def test_decisions_are_private_and_push_can_be_revoked(self, db_session, accounts):
        alice, bob, agent = accounts
        payload = mobile.Device(
            token="ExpoPushToken[test_device_001]", language="en", binding=uuid4(), timezone="UTC", start=0, end=0
        )
        await mobile.register(payload, alice, db_session)
        device = await db_session.get(MobileDevice, payload.token)
        decision = Aprobacion(
            agent_id=agent.id,
            solicitante_user_id=alice.id,
            propietario_user_id=alice.id,
            conversacion_id="qa",
            tipo_accion="qa",
            huella="a" * 64,
            contenido_json={"confidential": True},
            vista_previa="private text",
            idempotency_key=uuid4().hex,
            expira_en=utcnow() + timedelta(hours=1),
        )
        db_session.add(decision)
        await db_session.commit()
        assert not await mobile.list_alerts(bob, db_session)
        client = Mock(
            post=AsyncMock(
                return_value=httpx.Response(
                    200,
                    request=httpx.Request("POST", "https://example.org"),
                    json={"data": [{"status": "ok", "id": "ticket-id"}]},
                )
            )
        )
        for _ in range(2):
            await notifications.notify(db_session, device, alice, client)
        client.post.assert_awaited_once()
        assert list(device.receipts) == ["ticket-id"]
        message = client.post.call_args.kwargs["json"][0]
        assert message["data"] == {"kind": "approval", "ref": decision.id, "binding": str(payload.binding)}
        assert "private text" not in str(message) and "confidential" not in str(message)
        body = aprobaciones.DecisionWeb(canal="mobile_app", huella=decision.huella, conversacion_id="qa")
        result = await aprobaciones.rechazar(decision.id, body, alice, db_session)
        assert result["estado"] == "rechazada" and result["canal_decision"] == "mobile_app"
        assert not await mobile.list_alerts(alice, db_session)
        await mobile.unregister(payload.binding, bob, db_session)
        assert await db_session.get(MobileDevice, payload.token)
        await mobile.unregister(payload.binding, alice, db_session)
        assert not await db_session.get(MobileDevice, payload.token)

    async def test_expired_device_receipt_after_registration_refresh(self, db_session, accounts):
        alice, _, _ = accounts
        payload = mobile.Device(
            token="ExpoPushToken[test_device_002]", language="es", binding=uuid4(), timezone="UTC", start=0, end=0
        )
        await mobile.register(payload, alice, db_session)
        device = await db_session.get(MobileDevice, payload.token)
        now = int(utcnow().timestamp())
        device.receipts = {"old": now - 90000, "due": now - 910, "new": now}
        await db_session.commit()
        await mobile.register(payload, alice, db_session)
        await db_session.refresh(device)
        client = Mock(post=AsyncMock(side_effect=httpx.ReadTimeout("retry")))
        assert await notifications.check_receipts(db_session, device, client)
        assert device.receipts == {"due": now - 910, "new": now}
        client.post.assert_awaited_once_with(f"{notifications.PUSH_API}/getReceipts", json={"ids": ["due"]})
        client.post = AsyncMock(
            return_value=httpx.Response(
                200,
                request=httpx.Request("POST", "https://example.org"),
                json={"data": {"due": {"status": "error", "details": {"error": "DeviceNotRegistered"}}}},
            )
        )
        await notifications.notify(db_session, device, alice, client)
        await db_session.commit()
        assert not await db_session.get(MobileDevice, payload.token)
