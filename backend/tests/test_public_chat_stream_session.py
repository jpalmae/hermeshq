import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException

from hermeshq.routers import public_chat
from hermeshq.schemas.public_chat import SendMessageRequest


def _request(service):
    app = SimpleNamespace(state=SimpleNamespace(public_chat_service=service, event_broker=MagicMock()))
    return SimpleNamespace(app=app, headers={}, client=SimpleNamespace(host="1.2.3.4"))


class TestSendMessageReleasesSession(unittest.IsolatedAsyncioTestCase):
    async def test_db_session_is_closed_before_streaming(self):
        service = MagicMock()
        service.handle_cancel_request = AsyncMock(return_value=None)
        service.send_message = AsyncMock(return_value=("task-1", "agent-1"))
        db = AsyncMock()
        with patch.object(public_chat, "_get_service", return_value=service):
            response = await public_chat.send_message(
                "s1", SendMessageRequest(content="hola"), _request(service), "tok", db
            )
        db.close.assert_awaited_once()
        self.assertEqual(response.media_type, "text/event-stream")

    async def test_db_session_not_closed_early_on_error(self):
        service = MagicMock()
        service.handle_cancel_request = AsyncMock(return_value=None)
        service.send_message = AsyncMock(side_effect=ValueError("Rate limit exceeded"))
        db = AsyncMock()
        with (
            patch.object(public_chat, "_get_service", return_value=service),
            self.assertRaises(HTTPException),
        ):
            await public_chat.send_message("s1", SendMessageRequest(content="hola"), _request(service), "tok", db)
        db.close.assert_not_awaited()


class TestCancelRouteShortCircuits(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_message_never_creates_a_task(self):
        service = MagicMock()
        service.handle_cancel_request = AsyncMock(return_value="⏹️ Listo, cancelé la tarea en curso.")
        service.send_message = AsyncMock()
        db = MagicMock()
        db.close = AsyncMock()
        response = await public_chat.send_message(
            "s1", SendMessageRequest(content="para"), _request(service), "tok", db
        )
        service.send_message.assert_not_called()
        chunks = [chunk async for chunk in response.body_iterator]
        events = [json.loads(str(chunk).removeprefix("data: ")) for chunk in chunks if str(chunk).startswith("data: ")]
        self.assertEqual(events[0]["type"], "done")
        self.assertIn("cancelé", events[0]["content"])

    async def test_inflight_followup_streams_done_without_a_task(self):
        service = MagicMock()
        service.handle_cancel_request = AsyncMock(return_value=None)
        service.send_message = AsyncMock(
            return_value=(None, "⏳ Sigo trabajando en tu solicitud anterior (llevo 4 min).")
        )
        db = AsyncMock()
        with patch.object(public_chat, "_get_service", return_value=service):
            response = await public_chat.send_message(
                "s1", SendMessageRequest(content="y el informe?"), _request(service), "tok", db
            )
        db.close.assert_awaited_once()
        chunks = [chunk async for chunk in response.body_iterator]
        events = [json.loads(str(chunk).removeprefix("data: ")) for chunk in chunks if str(chunk).startswith("data: ")]
        self.assertEqual(events[0]["type"], "done")
        self.assertIn("solicitud anterior", events[0]["content"])


class _BrokerQueEntregaCompletado:
    def __init__(self, event: dict) -> None:
        self._event = event
        self._task = None

    def subscribe(self, handler) -> None:
        self._task = asyncio.get_running_loop().create_task(self._dispatch(handler))

    async def _dispatch(self, handler) -> None:
        await asyncio.sleep(0)
        await handler(self._event)

    def unsubscribe(self, handler) -> None:
        if self._task is not None:
            self._task.cancel()


class TestRespuestaSePersisteAntesDelDone(unittest.IsolatedAsyncioTestCase):
    async def test_el_done_no_se_emite_hasta_que_la_respuesta_esta_guardada(self) -> None:
        service = MagicMock()
        service.handle_cancel_request = AsyncMock(return_value=None)
        service.send_message = AsyncMock(return_value=("task-1", "agent-1"))
        service.save_assistant_message = AsyncMock()
        broker = _BrokerQueEntregaCompletado(
            {"type": "task.completed", "task_id": "task-1", "response": "RESPUESTA FINAL", "metadata": {}}
        )
        request = SimpleNamespace(
            app=SimpleNamespace(state=SimpleNamespace(public_chat_service=service, event_broker=broker)),
            headers={},
            client=SimpleNamespace(host="1.2.3.4"),
        )
        with patch.object(public_chat, "_get_service", return_value=service):
            response = await public_chat.send_message(
                "s1", SendMessageRequest(content="hola"), request, "tok", AsyncMock()
            )

        guardadas_al_emitir_done = []
        async for chunk in response.body_iterator:
            texto = str(chunk)
            if texto.startswith("data: ") and json.loads(texto.removeprefix("data: "))["type"] == "done":
                guardadas_al_emitir_done.append(service.save_assistant_message.await_count)

        self.assertEqual(guardadas_al_emitir_done, [1])
        service.save_assistant_message.assert_awaited_once_with("s1", "RESPUESTA FINAL")
