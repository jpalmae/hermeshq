from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import urllib.parse
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from hermeshq.services import admision, board, board_assigner
from hermeshq.services.board import Avisos
from hermeshq.services.task_lanes import task_class

PLUGIN_PATH = Path(__file__).resolve().parents[1] / "hermeshq" / "plugin_templates" / "hermeshq_board" / "__init__.py"
CONTROL_PATH = (
    Path(__file__).resolve().parents[1] / "hermeshq" / "plugin_templates" / "hermeshq_control" / "__init__.py"
)
_spec = importlib.util.spec_from_file_location("hermeshq_board_plugin", PLUGIN_PATH)
plugin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(plugin)

ENTORNO = {
    "HERMESHQ_INTERNAL_API_URL": "http://backend:8000/api/internal",
    "HERMESHQ_AGENT_ID": "agente-1",
    "HERMESHQ_AGENT_TOKEN": "token",
    "HERMESHQ_ATTEMPT_ID": "intento-9",
    "HERMESHQ_LEASE_GENERATION": "2",
}


class TestModelo:
    def test_todos_los_mappers_se_configuran(self) -> None:
        from sqlalchemy.orm import configure_mappers

        import hermeshq.models  # noqa: F401

        configure_mappers()

    def test_las_relaciones_de_dependencias_apuntan_a_cada_lado(self) -> None:
        from hermeshq.models.board import BoardTask, BoardTaskDep

        assert [c.name for c in BoardTask.dependencies.property.local_columns] == ["id"]
        assert [c.name for c in BoardTask.dependencies.property.remote_side] == ["task_id"]
        assert [c.name for c in BoardTaskDep.task.property.remote_side] == ["id"]
        assert [c.name for c in BoardTaskDep.depends_on.property.remote_side] == ["id"]


class TestInstalacionBase:
    def test_el_toolset_de_tablero_no_viene_activado_por_defecto(self) -> None:
        from hermeshq.services.managed_capabilities import list_standard_compatible_toolsets
        from hermeshq.services.runtime_profiles import (
            STANDARD_ENABLED_TOOLSETS,
            resolve_effective_toolsets,
        )

        assert board.BOARD_TOOLSET not in list_standard_compatible_toolsets()
        assert board.BOARD_TOOLSET not in STANDARD_ENABLED_TOOLSETS
        for perfil in ("standard", "technical"):
            activos, _ = resolve_effective_toolsets(perfil, None, None)
            assert board.BOARD_TOOLSET not in activos, perfil

    def test_el_plugin_sigue_disponible_para_el_que_lo_habilita(self) -> None:
        from hermeshq.services.managed_capabilities import list_managed_plugins

        encontrado = next(p for p in list_managed_plugins() if p["slug"] == board.BOARD_TOOLSET)
        assert encontrado["toolset"] == board.BOARD_TOOLSET
        assert not encontrado.get("system_only")


class TestClaseDeTarea:
    def test_una_ejecucion_de_tablero_es_trabajo_en_segundo_plano(self) -> None:
        assert task_class(SimpleNamespace(metadata_json={"board_task_id": "t1"})) == admision.SEGUNDO_PLANO

    def test_una_tarea_programada_sigue_siendo_cron(self) -> None:
        tarea = SimpleNamespace(metadata_json={"scheduled": True, "board_task_id": "t1"})
        assert task_class(tarea) == admision.CRON


class _CtxDeControl:
    def __init__(self) -> None:
        self.tools: dict = {}

    def register_tool(self, **kw) -> None:
        self.tools[kw["name"]] = kw


class TestToolsDelOperador:
    def _tools_y_llamadas(self) -> tuple[dict, list]:
        spec = importlib.util.spec_from_file_location("hq_control_tablero", CONTROL_PATH)
        modulo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(modulo)
        llamadas: list = []
        modulo._api_request = lambda metodo, ruta, payload=None: (
            llamadas.append((metodo, ruta, payload)) or json.dumps({"success": True})
        )
        modulo._con_confirmacion = lambda _nombre, handler: handler
        ctx = _CtxDeControl()
        modulo.register(ctx)
        return ctx.tools, llamadas

    def test_las_seis_tools_del_tablero_apuntan_a_rutas_reales_del_router_de_control(self) -> None:
        from hermeshq.routers import board_control

        canal, tarea = str(uuid.uuid4()), str(uuid.uuid4())
        argumentos = {
            "hq_control_board_list_channels": {},
            "hq_control_board_create_channel": {"name": "Operaciones", "agent_ids": ["a1"], "user_ids": []},
            "hq_control_board_set_agents": {"channel_id": canal, "ids": ["a1"]},
            "hq_control_board_list_tasks": {"channel_id": canal, "estado": "ready", "limit": 5},
            "hq_control_board_cancel_task": {"task_id": tarea},
            "hq_control_board_requeue_task": {"task_id": tarea},
        }
        tools, llamadas = self._tools_y_llamadas()
        del_tablero = sorted(nombre for nombre in tools if nombre.startswith("hq_control_board_"))
        assert del_tablero == sorted(argumentos)
        plantillas = [
            (
                metodo,
                "".join(
                    "[^/]+" if parte.startswith("{") else re.escape(parte)
                    for parte in re.split(r"(\{\w+\})", ruta.path)
                ),
            )
            for ruta in board_control.control_router.routes
            for metodo in ruta.methods
        ]
        for nombre, args in argumentos.items():
            assert json.loads(tools[nombre]["handler"](args))["success"] is True, nombre
            metodo, ruta, _ = llamadas[-1]
            camino = "/internal" + ruta.split("?")[0]
            assert any(m == metodo and re.fullmatch(p, camino) for m, p in plantillas), (nombre, metodo, camino)

        hechas = {nombre: llamadas[i] for i, nombre in enumerate(argumentos)}
        assert set(hechas["hq_control_board_create_channel"][2]) == {"name", "agent_ids", "user_ids"}
        assert hechas["hq_control_board_set_agents"][2]["ids"] == ["a1"]
        consulta = urllib.parse.urlparse(hechas["hq_control_board_list_tasks"][1]).query
        assert set(urllib.parse.parse_qs(consulta)) == {"channel_id", "estado", "limit"}

    def test_una_tool_sin_un_campo_obligatorio_no_llama_al_api(self) -> None:
        tools, llamadas = self._tools_y_llamadas()
        for nombre, args in (
            ("hq_control_board_create_channel", {"agent_ids": ["a1"]}),
            ("hq_control_board_set_agents", {"ids": ["a1"]}),
            ("hq_control_board_cancel_task", {"task_id": "  "}),
            ("hq_control_board_requeue_task", {}),
        ):
            assert json.loads(tools[nombre]["handler"](args))["success"] is False, nombre
        assert llamadas == []

    def test_solo_cancelar_pide_confirmacion(self) -> None:
        tools, _ = self._tools_y_llamadas()
        del_tablero = {nombre for nombre in tools if nombre.startswith("hq_control_board_")}
        con_confirmacion = {nombre for nombre in del_tablero if "confirmado_por_el_usuario" in str(tools[nombre])}
        assert con_confirmacion == {"hq_control_board_cancel_task"}


class TestPrompt:
    def test_incluye_pedido_dependencias_e_hilo_sin_repetir_el_pedido(self) -> None:
        canal = SimpleNamespace(name="Operaciones")
        tarea = SimpleNamespace(number=7, title="Revisar disco", body="Revisa el disco del servidor 2")
        dependencia = SimpleNamespace(number=6, title="Backup")
        posts = [
            SimpleNamespace(kind="report", body="Revisa el disco del servidor 2"),
            SimpleNamespace(kind="update", body="Mitad del análisis hecho"),
        ]
        prompt = board.build_prompt(tarea, canal, [(dependencia, "Backup completado")], posts)
        assert "Tarea #7 del tablero «Operaciones»: Revisar disco" in prompt
        assert prompt.count("Revisa el disco del servidor 2") == 1
        assert "#6 «Backup» — Resultado: Backup completado" in prompt
        assert "[update] Mitad del análisis hecho" in prompt
        assert "hq_board_entregar" in prompt

    def test_sin_dependencias_ni_hilo_solo_lleva_el_pedido(self) -> None:
        tarea = SimpleNamespace(number=1, title="Algo", body="Haz algo")
        prompt = board.build_prompt(tarea, SimpleNamespace(name="Ops"), [], [])
        assert "Dependencias" not in prompt
        assert "Hilo previo" not in prompt
        assert "Haz algo" in prompt


class TestSlug:
    def test_normaliza_acentos_espacios_y_simbolos(self) -> None:
        assert board._normalizar_slug("  Operaciones Ñandú #1 ") == "operaciones-nandu-1"

    def test_valida(self) -> None:
        assert board._slug_valido("operaciones-1")
        assert not board._slug_valido("Operaciones")
        assert not board._slug_valido("-ops")
        assert not board._slug_valido("a" * 65)


def _resultado(valores: list[str]):
    return SimpleNamespace(scalars=MagicMock(return_value=SimpleNamespace(all=MagicMock(return_value=valores))))


class TestEmisor:
    async def test_publica_para_miembros_y_administradores(self) -> None:
        broker = MagicMock()
        broker.publish = AsyncMock()
        session = AsyncMock()
        session.execute = AsyncMock(side_effect=[_resultado(["agente-1"]), _resultado(["usuario-1"])])
        session.scalars = AsyncMock(return_value=SimpleNamespace(all=MagicMock(return_value=["admin-1"])))

        class Fabrica:
            def __call__(self):
                return self

            async def __aenter__(self):
                return session

            async def __aexit__(self, *args):
                return None

        await board_assigner.creador_de_emisor(broker, Fabrica())("canal-1", "tarea-1")

        broker.publish.assert_awaited_once()
        evento = broker.publish.await_args.args[0]
        audiencia = broker.publish.await_args.kwargs["audience"]
        assert evento == {"type": board.BOARD_EVENT_TYPE, "channel_id": "canal-1", "task_id": "tarea-1"}
        assert audiencia.agent_ids == frozenset({"agente-1"})
        assert audiencia.user_ids == frozenset({"usuario-1", "admin-1"})

    async def test_sin_broker_no_consulta_nada(self) -> None:
        fabrica = MagicMock()
        await board_assigner.creador_de_emisor(None, fabrica)("canal-1", None)
        fabrica.assert_not_called()


class TestAvisos:
    async def test_publica_cada_aviso_una_vez(self) -> None:
        emisor = AsyncMock()
        avisos = Avisos()
        avisos.avisar("c1", "t1")
        avisos.avisar("c1", None)
        await avisos.publicar(emisor)
        assert emisor.await_args_list[0].args == ("c1", "t1")
        assert emisor.await_args_list[1].args == ("c1", None)
        assert avisos.pendientes == []

    async def test_un_emisor_que_falla_no_detiene_el_resto(self) -> None:
        emisor = AsyncMock(side_effect=[RuntimeError("caído"), None])
        avisos = Avisos()
        avisos.avisar("c1", "t1")
        avisos.avisar("c1", "t2")
        await avisos.publicar(emisor)
        assert emisor.await_count == 2
        assert avisos.pendientes == []

    async def test_sin_emisor_descarta_los_avisos(self) -> None:
        avisos = Avisos()
        avisos.avisar("c1", "t1")
        await avisos.publicar(None)
        assert avisos.pendientes == []


class TestBucleDelAsignador:
    async def test_supera_un_ciclo_fallido_y_avisa_cuando_crea_tareas(self) -> None:
        avisado = asyncio.Event()
        asignador = board_assigner.BoardAssigner(
            MagicMock(),
            None,
            interval_seconds=0.01,
            max_attempts=3,
            max_per_tick=1,
            on_tasks_created=avisado.set,
        )
        asignador.tick = AsyncMock(side_effect=[RuntimeError("base caída"), True])
        asignador.start()
        try:
            await asyncio.wait_for(avisado.wait(), timeout=2)
            assert asignador.tick.await_count == 2
            assert board_assigner._actual is asignador
        finally:
            await asignador.stop()
        assert board_assigner._actual is None
        assert asignador._task is None

    def test_notify_despierta_al_asignador_activo(self) -> None:
        asignador = board_assigner.BoardAssigner(MagicMock(), None, interval_seconds=60, max_attempts=3, max_per_tick=1)
        board_assigner._actual = asignador
        try:
            assert not asignador._wakeup.is_set()
            board_assigner.notify()
            assert asignador._wakeup.is_set()
        finally:
            board_assigner._actual = None

    def test_notify_sin_asignador_no_falla(self) -> None:
        assert board_assigner._actual is None
        board_assigner.notify()


class TestPlugin:
    def test_registra_seis_tools_con_su_toolset(self) -> None:
        registradas = []
        plugin.register(SimpleNamespace(register_tool=lambda **kw: registradas.append(kw)))
        assert [t["name"] for t in registradas] == [
            "hq_board_listar",
            "hq_board_crear_tarea",
            "hq_board_ver",
            "hq_board_publicar",
            "hq_board_bloquear",
            "hq_board_entregar",
        ]
        assert {t["toolset"] for t in registradas} == {"hermeshq_board"}
        publicar = next(t for t in registradas if t["name"] == "hq_board_publicar")
        assert publicar["schema"]["parameters"]["required"] == ["mensaje"]

    def test_los_campos_obligatorios_se_rechazan_sin_llamar_al_servidor(self) -> None:
        with patch.object(plugin, "_llamar", new_callable=MagicMock) as llamar:
            assert json.loads(plugin.hq_board_publicar_tool({}))["error"] == "'mensaje' es obligatorio"
            assert json.loads(plugin.hq_board_bloquear_tool({}))["error"] == "'motivo' es obligatorio"
            assert json.loads(plugin.hq_board_entregar_tool({}))["error"] == "'resultado' es obligatorio"
            assert "obligatorios" in json.loads(plugin.hq_board_crear_tarea_tool({"canal": "ops"}))["error"]
            assert "obligatorios" in json.loads(plugin.hq_board_crear_tarea_tool({"titulo": "Algo"}))["error"]
        llamar.assert_not_called()

    def test_la_prioridad_fuera_de_rango_se_rechaza(self) -> None:
        args = {"canal": "ops", "titulo": "Algo", "prioridad": 11}
        with patch.object(plugin, "_llamar", new_callable=MagicMock) as llamar:
            assert "0 (más urgente) a 9" in json.loads(plugin.hq_board_crear_tarea_tool(args))["error"]
        llamar.assert_not_called()

    def test_crear_tarea_envia_el_cuerpo_y_resume_la_respuesta(self) -> None:
        respuesta = {"id": "t9", "number": 9, "title": "Algo", "status": "ready", "waiting_for": []}
        with patch.object(plugin, "_llamar", return_value=respuesta) as llamar:
            resultado = json.loads(
                plugin.hq_board_crear_tarea_tool(
                    {"canal": "ops", "titulo": "Algo", "descripcion": "Detalle", "depende_de": ["3"]}
                )
            )
        llamar.assert_called_once_with(
            "POST",
            "/control/board/tareas",
            {"canal": "ops", "titulo": "Algo", "descripcion": "Detalle", "prioridad": 5, "depende_de": ["3"]},
        )
        assert resultado["success"] is True
        assert resultado["numero"] == 9

    def test_crear_tarea_devuelve_el_error_del_servidor(self) -> None:
        error = {"success": False, "error": "El agente no es miembro del canal"}
        with patch.object(plugin, "_llamar", return_value=error):
            assert json.loads(plugin.hq_board_crear_tarea_tool({"canal": "ops", "titulo": "Algo"})) == error

    def test_listar_sin_canales_lo_dice(self) -> None:
        with (
            patch.object(plugin, "_canales", return_value=[]),
            patch.object(plugin, "_llamar", new_callable=MagicMock) as llamar,
        ):
            resultado = json.loads(plugin.hq_board_listar_tool({}))
        assert resultado == {"success": False, "error": "No eres miembro de ningún canal del tablero.", "canales": []}
        llamar.assert_not_called()

    def test_listar_rechaza_un_canal_ajeno_y_nombra_los_suyos(self) -> None:
        canales = [{"id": "c1", "slug": "ops", "name": "Operaciones"}]
        with (
            patch.object(plugin, "_canales", return_value=canales),
            patch.object(plugin, "_llamar", new_callable=MagicMock) as llamar,
        ):
            resultado = json.loads(plugin.hq_board_listar_tool({"canal": "otro"}))
        assert "No eres miembro del canal «otro»" in resultado["error"]
        assert "Tus canales: ops" in resultado["error"]
        llamar.assert_not_called()

    def test_listar_resume_las_tareas(self) -> None:
        canales = [{"id": "c1", "slug": "ops", "name": "Operaciones", "tareas": {"ready": 2, "done": 5}}]
        tareas = {
            "tareas": [
                {
                    "id": "t1",
                    "number": 1,
                    "title": "Revisar",
                    "status": "ready",
                    "priority": 5,
                    "attempt_count": 0,
                    "depends_on": [],
                    "waiting_for": [],
                }
            ]
        }
        with (
            patch.object(plugin, "_canales", return_value=canales),
            patch.object(plugin, "_llamar", return_value=tareas) as llamar,
        ):
            resultado = json.loads(plugin.hq_board_listar_tool({"estado": "ready", "limite": 5}))
        llamar.assert_called_once_with("GET", "/control/board/tareas?limite=5&estado=ready")
        assert resultado["canales"] == [{"canal": "ops", "nombre": "Operaciones", "pendientes": 2}]
        assert resultado["tareas"] == [
            {
                "id": "t1",
                "numero": 1,
                "titulo": "Revisar",
                "estado": "ready",
                "prioridad": 5,
                "asignada_a": None,
                "intentos": 0,
                "depende_de": [],
                "espera": [],
                "bloqueada_por": None,
            }
        ]

    def test_publicar_usa_la_tarea_que_se_esta_ejecutando(self) -> None:
        tarea_actual = json.dumps({"metadata": {"board_task_id": "tarea-actual"}})
        with (
            patch.dict(os.environ, {**ENTORNO, "HERMESHQ_TASK_PAYLOAD": tarea_actual}, clear=False),
            patch.object(plugin, "_llamar", return_value={"success": True, "estado": "in_progress"}) as llamar,
        ):
            resultado = json.loads(plugin.hq_board_publicar_tool({"mensaje": "avance"}))
        llamar.assert_called_once_with("POST", "/control/board/tareas/tarea-actual/publicar", {"mensaje": "avance"})
        assert resultado["accion"] == "avance publicado"

    def test_publicar_por_numero_requiere_el_canal(self) -> None:
        with patch.dict(os.environ, {**ENTORNO, "HERMESHQ_TASK_PAYLOAD": ""}, clear=False):
            resultado = json.loads(plugin.hq_board_publicar_tool({"mensaje": "avance", "tarea": "#3"}))
        assert "indica también el canal" in resultado["error"]

    def test_publicar_por_numero_busca_en_el_canal(self) -> None:
        with (
            patch.dict(os.environ, {**ENTORNO, "HERMESHQ_TASK_PAYLOAD": ""}, clear=False),
            patch.object(plugin, "_llamar", return_value={"tareas": [{"id": "t3"}]}) as llamar,
        ):
            plugin.hq_board_publicar_tool({"mensaje": "avance", "tarea": "3", "canal": "ops"})
        assert llamar.call_args_list[0].args == ("GET", "/control/board/tareas?canal=ops&numero=3")
        assert llamar.call_args_list[1].args == ("POST", "/control/board/tareas/t3/publicar", {"mensaje": "avance"})

    def test_publicar_por_numero_con_un_canal_erroneo_nombra_los_suyos(self) -> None:
        respuestas = [
            {"success": False, "status_code": 404, "error": "El canal no existe"},
            [{"slug": "ops", "name": "Operaciones"}, {"slug": "soporte", "name": "Soporte"}],
        ]
        with (
            patch.dict(os.environ, {**ENTORNO, "HERMESHQ_TASK_PAYLOAD": ""}, clear=False),
            patch.object(plugin, "_llamar", side_effect=respuestas) as llamar,
        ):
            resultado = json.loads(
                plugin.hq_board_publicar_tool({"mensaje": "avance", "tarea": "#3", "canal": "Operaciones"})
            )
        assert resultado["success"] is False
        assert "El canal no existe" in resultado["error"] and "Tus canales: ops, soporte." in resultado["error"]
        assert [c.args[0] for c in llamar.call_args_list] == ["GET", "GET"]

    def test_la_peticion_lleva_las_credenciales_y_el_intento(self) -> None:
        respuesta = MagicMock()
        respuesta.__enter__.return_value.read.return_value = b"[]"
        with (
            patch.dict(os.environ, ENTORNO, clear=False),
            patch.object(plugin.urllib.request, "urlopen", return_value=respuesta) as urlopen,
        ):
            plugin._api_request("GET", "/control/board/canales")
        peticion = urlopen.call_args.args[0]
        assert peticion.full_url == "http://backend:8000/api/internal/control/board/canales"
        assert peticion.get_header("X-hermeshq-agent-id") == "agente-1"
        assert peticion.get_header("X-hermeshq-attempt-id") == "intento-9"
        assert peticion.get_header("X-hermeshq-lease-generation") == "2"

    def test_sin_configuracion_lo_dice(self) -> None:
        with patch.dict(os.environ, {"HERMESHQ_INTERNAL_API_URL": "", "HERMESHQ_AGENT_ID": ""}, clear=False):
            assert "not configured" in json.loads(plugin._api_request("GET", "/x"))["error"]

    def test_un_error_http_devuelve_el_mensaje_del_servidor(self) -> None:
        error = plugin.urllib.error.HTTPError(
            "http://x", 403, "Forbidden", None, MagicMock(read=lambda: b'{"detail": {"error": "no eres miembro"}}')
        )
        with (
            patch.dict(os.environ, ENTORNO, clear=False),
            patch.object(plugin.urllib.request, "urlopen", side_effect=error),
        ):
            assert json.loads(plugin._api_request("GET", "/x")) == {
                "success": False,
                "status_code": 403,
                "error": "no eres miembro",
            }
