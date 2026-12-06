from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request


def _task_payload() -> dict:
    raw = os.environ.get("HERMESHQ_TASK_PAYLOAD", "")
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _tarea_actual() -> str:
    metadata = _task_payload().get("metadata")
    if not isinstance(metadata, dict):
        return ""
    return str(metadata.get("board_task_id") or "").strip()


def _check_requirements():
    return bool(
        os.environ.get("HERMESHQ_INTERNAL_API_URL")
        and os.environ.get("HERMESHQ_AGENT_ID")
        and os.environ.get("HERMESHQ_AGENT_TOKEN")
    )


def _api_request(method: str, path: str, payload: dict | None = None) -> str:
    base_url = os.environ.get("HERMESHQ_INTERNAL_API_URL", "").rstrip("/")
    agent_id = os.environ.get("HERMESHQ_AGENT_ID", "")
    agent_token = os.environ.get("HERMESHQ_AGENT_TOKEN", "")
    if not base_url or not agent_id or not agent_token:
        return json.dumps(
            {"success": False, "error": "HermesHQ internal communication is not configured in this runtime"}
        )
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        f"{base_url}{path}",
        data=data,
        method=method.upper(),
        headers={
            "Content-Type": "application/json",
            "X-HermesHQ-Agent-ID": agent_id,
            "X-HermesHQ-Agent-Token": agent_token,
            "X-HermesHQ-Attempt-ID": os.environ.get("HERMESHQ_ATTEMPT_ID", ""),
            "X-HermesHQ-Lease-Generation": os.environ.get("HERMESHQ_LEASE_GENERATION", ""),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace").strip()
        try:
            parsed = json.loads(body) if body else {}
        except (json.JSONDecodeError, ValueError):
            parsed = {}
        detail = parsed.get("detail") if isinstance(parsed, dict) else None
        if isinstance(detail, dict):
            mensaje = detail.get("error") or detail.get("codigo") or body
        else:
            mensaje = detail or body or str(exc)
        return json.dumps({"success": False, "status_code": exc.code, "error": mensaje}, ensure_ascii=False)
    except Exception as exc:  # noqa: BLE001
        return json.dumps({"success": False, "error": str(exc)})


def _llamar(method: str, path: str, payload: dict | None = None) -> dict:
    texto = _api_request(method, path, payload)
    try:
        parsed = json.loads(texto)
    except (json.JSONDecodeError, ValueError):
        return {"success": False, "error": texto[:500]}
    return parsed


def _texto(args, campo: str) -> str:
    valor = args.get(campo) if isinstance(args, dict) else None
    return "" if valor is None else str(valor).strip()


def _resumen(tarea: dict) -> dict:
    return {
        "id": tarea.get("id"),
        "numero": tarea.get("number"),
        "titulo": tarea.get("title"),
        "estado": tarea.get("status"),
        "prioridad": tarea.get("priority"),
        "asignada_a": tarea.get("assigned_agent_name"),
        "intentos": tarea.get("attempt_count", 0),
        "depende_de": tarea.get("depends_on") or [],
        "espera": tarea.get("waiting_for") or [],
        "bloqueada_por": tarea.get("blocked_reason"),
    }


def _canales() -> list[dict]:
    respuesta = _llamar("GET", "/control/board/canales")
    canales = respuesta if isinstance(respuesta, list) else []
    return [c for c in canales if isinstance(c, dict)]


def _es_id(valor: str) -> bool:
    return len(valor) == 36 and valor.count("-") == 4


def _resolver_tarea(args, canal: str) -> tuple[str | None, dict]:
    referencia = _texto(args, "tarea")
    if not referencia:
        actual = _tarea_actual()
        if not actual:
            return None, {
                "success": False,
                "error": "Indica la tarea (número o id); aquí no estás ejecutando una tarea del tablero.",
            }
        return actual, {}
    referencia = referencia.lstrip("#")
    if _es_id(referencia):
        return referencia, {}
    if not referencia.isdigit():
        return None, {"success": False, "error": "La tarea se indica por número (por ejemplo 3 o #3) o por su id."}
    if not canal:
        return None, {"success": False, "error": "Para usar el número indica también el canal."}
    params = urllib.parse.urlencode({"canal": canal, "numero": referencia})
    respuesta = _llamar("GET", f"/control/board/tareas?{params}")
    if not isinstance(respuesta, dict) or "tareas" not in respuesta:
        propios = ", ".join(sorted(str(c.get("slug")) for c in _canales()))
        detalle = respuesta.get("error") if isinstance(respuesta, dict) else None
        return None, {
            "success": False,
            "error": f"Canal «{canal}»: {detalle or 'no se pudo consultar'}"
            + (f". Tus canales: {propios}." if propios else "."),
        }
    tareas = respuesta["tareas"]
    if not tareas:
        return None, {"success": False, "error": f"No encontré la tarea #{referencia} en el canal {canal}."}
    return str(tareas[0].get("id")), {}


def hq_board_listar_tool(args, **_kwargs):
    try:
        canal = _texto(args, "canal")
        estado = _texto(args, "estado")
        numero = _texto(args, "numero").lstrip("#")
        limite = max(1, min(int(args.get("limite") or 20), 100))
    except (TypeError, ValueError) as exc:
        return json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False)
    canales = _canales()
    if not canales:
        return json.dumps(
            {"success": False, "error": "No eres miembro de ningún canal del tablero.", "canales": []},
            ensure_ascii=False,
        )
    conocidos = {str(c.get("slug")): c for c in canales}
    conocidos.update({str(c.get("id")): c for c in canales})
    if canal and canal not in conocidos:
        nombres = ", ".join(sorted(str(c.get("slug")) for c in canales))
        return json.dumps(
            {"success": False, "error": f"No eres miembro del canal «{canal}». Tus canales: {nombres}."},
            ensure_ascii=False,
        )
    params: dict = {"limite": limite}
    if canal:
        params["canal"] = canal
    if estado:
        params["estado"] = estado
    if numero.isdigit():
        params["numero"] = numero
    respuesta = _llamar("GET", f"/control/board/tareas?{urllib.parse.urlencode(params)}")
    if "tareas" not in respuesta:
        return json.dumps(respuesta, ensure_ascii=False)
    return json.dumps(
        {
            "success": True,
            "canales": [
                {
                    "canal": c.get("slug"),
                    "nombre": c.get("name"),
                    "pendientes": sum(
                        v for k, v in (c.get("tareas") or {}).items() if k not in ("done", "failed", "cancelled")
                    ),
                }
                for c in canales
            ],
            "tareas": [_resumen(t) for t in respuesta["tareas"]],
        },
        ensure_ascii=False,
    )


def hq_board_crear_tarea_tool(args, **_kwargs):
    try:
        canal = _texto(args, "canal")
        titulo = _texto(args, "titulo")
        descripcion = _texto(args, "descripcion")
        prioridad = int(args.get("prioridad") or 5)
        depende_de = [str(x).strip() for x in (args.get("depende_de") or []) if str(x).strip()]
    except (TypeError, ValueError) as exc:
        return json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False)
    if not canal or not titulo:
        return json.dumps({"success": False, "error": "'canal' y 'titulo' son obligatorios"}, ensure_ascii=False)
    if not 0 <= prioridad <= 9:
        return json.dumps({"success": False, "error": "La prioridad va de 0 (más urgente) a 9."}, ensure_ascii=False)
    respuesta = _llamar(
        "POST",
        "/control/board/tareas",
        {
            "canal": canal,
            "titulo": titulo,
            "descripcion": descripcion,
            "prioridad": prioridad,
            "depende_de": depende_de,
        },
    )
    if "error" in respuesta:
        return json.dumps(respuesta, ensure_ascii=False)
    return json.dumps(
        {
            "success": True,
            "id": respuesta.get("id"),
            "numero": respuesta.get("number"),
            "titulo": respuesta.get("title"),
            "estado": respuesta.get("status"),
            "espera": respuesta.get("waiting_for") or [],
            "nota": "La toma el agente miembro del canal que esté libre cuando sus dependencias estén hechas.",
        },
        ensure_ascii=False,
    )


def hq_board_ver_tool(args, **_kwargs):
    try:
        canal = _texto(args, "canal")
    except (TypeError, ValueError) as exc:
        return json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False)
    tarea_id, error = _resolver_tarea(args, canal)
    if error:
        return json.dumps(error, ensure_ascii=False)
    detalle = _llamar("GET", f"/control/board/tareas/{tarea_id}")
    if "id" not in detalle:
        return json.dumps(detalle, ensure_ascii=False)
    return json.dumps(
        {
            "success": True,
            **_resumen(detalle),
            "pedido": detalle.get("body"),
            "resultado": detalle.get("result"),
            "hilo": [
                {"autor": p.get("author_name") or p.get("author_type"), "tipo": p.get("kind"), "texto": p.get("body")}
                for p in detalle.get("posts") or []
            ],
        },
        ensure_ascii=False,
    )


def _sobre_tarea_actual(args, canal: str, accion: str, path: str, payload: dict) -> str:
    tarea_id, error = _resolver_tarea(args, canal)
    if error:
        return json.dumps(error, ensure_ascii=False)
    respuesta = _llamar("POST", f"/control/board/tareas/{tarea_id}/{path}", payload)
    if "error" in respuesta:
        return json.dumps(respuesta, ensure_ascii=False)
    return json.dumps({**respuesta, "accion": accion}, ensure_ascii=False)


def _campo_obligatorio(args, campo: str) -> tuple[str, str | None]:
    valor = args.get(campo) if isinstance(args, dict) else None
    texto = str(valor or "").strip()
    if not texto:
        return "", json.dumps({"success": False, "error": f"'{campo}' es obligatorio"}, ensure_ascii=False)
    return texto, None


def hq_board_publicar_tool(args, **_kwargs):
    mensaje, error = _campo_obligatorio(args, "mensaje")
    if error:
        return error
    return _sobre_tarea_actual(args, _texto(args, "canal"), "avance publicado", "publicar", {"mensaje": mensaje})


def hq_board_bloquear_tool(args, **_kwargs):
    motivo, error = _campo_obligatorio(args, "motivo")
    if error:
        return error
    return _sobre_tarea_actual(args, _texto(args, "canal"), "tarea bloqueada", "bloquear", {"motivo": motivo})


def hq_board_entregar_tool(args, **_kwargs):
    resultado, error = _campo_obligatorio(args, "resultado")
    if error:
        return error
    return _sobre_tarea_actual(args, _texto(args, "canal"), "resultado entregado", "entregar", {"resultado": resultado})


def register(ctx):
    ctx.register_tool(
        name="hq_board_listar",
        toolset="hermeshq_board",
        schema={
            "name": "hq_board_listar",
            "description": (
                "Lista las tareas de los canales de trabajo compartido de los que formas parte. Úsalo cuando "
                "pregunten qué hay pendiente, qué te toca o en qué va una tarea del tablero."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "canal": {
                        "type": "string",
                        "description": "Identificador del canal. Sin él, busca en todos tus canales.",
                    },
                    "estado": {
                        "type": "string",
                        "description": "ready, assigned, in_progress, blocked, done, failed o cancelled.",
                    },
                    "numero": {"type": "string", "description": "Número de una tarea concreta; requiere canal."},
                    "limite": {"type": "integer", "description": "Cuántas tareas listar (1-100, por defecto 20)."},
                },
            },
        },
        handler=hq_board_listar_tool,
        check_fn=_check_requirements,
        description="List the tasks of your shared work channels",
        emoji="🗂️",
    )
    ctx.register_tool(
        name="hq_board_crear_tarea",
        toolset="hermeshq_board",
        schema={
            "name": "hq_board_crear_tarea",
            "description": (
                "Crea una tarea en un canal del tablero; la toma el agente miembro que esté libre. Úsalo para delegar "
                "trabajo o dividir un proyecto en tareas. Una tarea no se asigna hasta que las de depende_de estén hechas."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "canal": {"type": "string", "description": "Identificador del canal."},
                    "titulo": {"type": "string", "description": "Título breve de la tarea."},
                    "descripcion": {
                        "type": "string",
                        "description": "Qué hay que hacer y con qué criterio se considera hecho.",
                    },
                    "prioridad": {"type": "integer", "description": "De 0 (más urgente) a 9; por defecto 5."},
                    "depende_de": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Números o ids de tareas del mismo canal que deben estar hechas antes.",
                    },
                },
                "required": ["canal", "titulo"],
            },
        },
        handler=hq_board_crear_tarea_tool,
        check_fn=_check_requirements,
        description="Create a task in one of your shared work channels",
        emoji="➕",
    )
    ctx.register_tool(
        name="hq_board_ver",
        toolset="hermeshq_board",
        schema={
            "name": "hq_board_ver",
            "description": "Muestra una tarea del tablero con su hilo: pedido, avances y resultado.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tarea": {
                        "type": "string",
                        "description": "Número (3 o #3) o id de la tarea. Si omites, la tarea del tablero que estás ejecutando.",
                    },
                    "canal": {
                        "type": "string",
                        "description": "Identificador del canal; hace falta si indicas la tarea por número.",
                    },
                },
            },
        },
        handler=hq_board_ver_tool,
        check_fn=_check_requirements,
        description="Show a board task with its thread",
        emoji="🔎",
    )
    ctx.register_tool(
        name="hq_board_publicar",
        toolset="hermeshq_board",
        schema={
            "name": "hq_board_publicar",
            "description": (
                "Publica un avance real en el hilo de la tarea del tablero que estás ejecutando: qué comprobaste, "
                "qué encontraste. No lo uses para decir que sigues trabajando sin datos nuevos."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "mensaje": {"type": "string", "description": "El avance, breve."},
                    "tarea": {"type": "string", "description": "Solo si no es la tarea que estás ejecutando."},
                    "canal": {"type": "string", "description": "Solo si indicas la tarea por número."},
                },
                "required": ["mensaje"],
            },
        },
        handler=hq_board_publicar_tool,
        check_fn=_check_requirements,
        description="Post a progress update on the board task you are running",
        emoji="📈",
    )
    ctx.register_tool(
        name="hq_board_bloquear",
        toolset="hermeshq_board",
        schema={
            "name": "hq_board_bloquear",
            "description": (
                "Bloquea la tarea del tablero que estás ejecutando cuando no puedes continuar (falta un dato, un "
                "permiso o una decisión). Explica el motivo: una persona lo verá en el hilo."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "motivo": {"type": "string", "description": "Por qué no puedes continuar y qué hace falta."},
                    "tarea": {"type": "string", "description": "Solo si no es la tarea que estás ejecutando."},
                    "canal": {"type": "string", "description": "Solo si indicas la tarea por número."},
                },
                "required": ["motivo"],
            },
        },
        handler=hq_board_bloquear_tool,
        check_fn=_check_requirements,
        description="Block the board task you are running, with the reason",
        emoji="⛔",
    )
    ctx.register_tool(
        name="hq_board_entregar",
        toolset="hermeshq_board",
        schema={
            "name": "hq_board_entregar",
            "description": (
                "Entrega el resultado de la tarea del tablero que estás ejecutando y la marca como hecha. Describe "
                "qué se hizo y cuál fue el resultado, con lo que alguien necesitaría para revisarlo."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "resultado": {"type": "string", "description": "Qué se hizo y cuál fue el resultado."},
                    "tarea": {"type": "string", "description": "Solo si no es la tarea que estás ejecutando."},
                    "canal": {"type": "string", "description": "Solo si indicas la tarea por número."},
                },
                "required": ["resultado"],
            },
        },
        handler=hq_board_entregar_tool,
        check_fn=_check_requirements,
        description="Deliver the result of the board task you are running",
        emoji="✅",
    )
