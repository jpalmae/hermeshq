#!/usr/bin/env python3
"""Batería funcional para una instalación limpia de HermesHQ.

Corre DENTRO de la VM contra http://localhost. Solo usa stdlib.

  ADMIN_PASS=... PUGET_KEY=... ZAI_KEY=... python3 vm_battery.py

Deja el detalle en ~/battery-report.json y sale con 1 si algo falla.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

# Toda la API sale por el nginx del frontend (el camino real de producción:
# pasa por sus rate-limits). El backend no expone su puerto al host.
BASE = os.environ.get("HQ_BASE", "http://localhost:3420")
API = BASE + "/api"
FRONT = BASE
_MIN_GAP = 0.22  # nginx limita /api/ a 5 r/s: espaciar cada request
_LAST = [0.0]
ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASS = os.environ["ADMIN_PASS"]
PUGET_KEY = os.environ.get("PUGET_KEY", "")
ZAI_KEY = os.environ.get("ZAI_KEY", "")
REPO = os.path.expanduser(os.environ.get("HQ_REPO", "~/hermeshq"))
PUGET_HOST = "puget.sixmanager.io"
PUGET_URL = f"https://{PUGET_HOST}/v1"
MODEL = "qwen3.8-27b"
TERMINAL = ("completed", "failed", "cancelled", "canceled")
RUN = time.strftime("%m%d%H%M")
REPORT = os.path.expanduser("~/battery-report.json")
RESULTS: list[dict] = []
CTX: dict = {}


class Fail(Exception):
    pass


def check(cid, name, fn):
    t0 = time.time()
    try:
        detail = fn()
        RESULTS.append({"id": cid, "name": name, "ok": True, "detail": str(detail)[:400], "secs": round(time.time() - t0, 1)})
        print(f"PASS {cid} {name} ({time.time() - t0:.0f}s) :: {str(detail)[:140]}", flush=True)
    except Exception as exc:  # noqa: BLE001
        msg = f"{type(exc).__name__}: {exc}"
        RESULTS.append({"id": cid, "name": name, "ok": False, "detail": msg[:600], "secs": round(time.time() - t0, 1)})
        print(f"FAIL {cid} {name} ({time.time() - t0:.0f}s) :: {msg[:260]}", flush=True)


# ── HTTP ───────────────────────────────────────────────────────────────


def _pace():
    wait = _MIN_GAP - (time.monotonic() - _LAST[0])
    if wait > 0:
        time.sleep(wait)
    _LAST[0] = time.monotonic()


def req(method, path, token=None, body=None, headers=None, base=API, timeout=90):
    _pace()
    h = {"User-Agent": "hq-battery/1.0"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    if headers:
        h.update(headers)
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    r = urllib.request.Request(base + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw, status = resp.read(), resp.status
    except urllib.error.HTTPError as exc:
        raw, status = exc.read(), exc.code
    try:
        parsed = json.loads(raw) if raw else None
    except ValueError:
        parsed = raw.decode("utf-8", "replace")
    return status, parsed


def must(method, path, token=None, body=None, headers=None, expect=(200, 201, 204), base=API, timeout=90):
    status, parsed = req(method, path, token, body, headers, base, timeout)
    if status not in expect:
        raise Fail(f"{method} {path} → HTTP {status}: {str(parsed)[:220]}")
    return None if status == 204 else parsed


def login(username=ADMIN_USER, password=ADMIN_PASS):
    status, d = req("POST", "/auth/login", body={"username": username, "password": password})
    if status != 200 or not isinstance(d, dict) or "access_token" not in d:
        raise Fail(f"login {username} → HTTP {status}: {str(d)[:160]}")
    return d["access_token"]


def chat_sse(path, headers, body=None, timeout=480):
    _pace()
    h = {"User-Agent": "hq-battery/1.0", **headers}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    r = urllib.request.Request(API + path, data=data, headers=h, method="POST")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            for line in resp:
                line = line.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                event = json.loads(line[5:].strip())
                if event.get("type") in ("done", "error", "cancelled"):
                    return resp.status, event
            return resp.status, {"type": "eof"}
    except urllib.error.HTTPError as exc:
        return exc.code, {"type": "http_error", "content": exc.read().decode("utf-8", "replace")[:240]}


def docker_raw(*args, timeout=90):
    """(rc, stdout, stderr) sin asumir que rc≠0 es un error del harness.

    curl devuelve rc≠0 cuando el proxy deniega, que es justo lo que se
    quiere observar; solo se cambia a sudo si docker mismo se queja de permisos."""
    err = ""
    for cmd in (["docker"], ["sudo", "-n", "docker"]):
        try:
            p = subprocess.run(cmd + list(args), capture_output=True, text=True, timeout=timeout)
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            err = str(exc)
            continue
        denied = any(k in p.stderr.lower() for k in ("permission denied", "cannot connect", "got permission"))
        if p.returncode == 0 or not denied:
            return p.returncode, p.stdout, p.stderr
        err = p.stderr
    raise Fail(f"docker {' '.join(args)}: {err.strip()[:220]}")


def docker(*args, timeout=90):
    rc, out, err = docker_raw(*args, timeout=timeout)
    if rc != 0:
        raise Fail(f"docker {' '.join(args)} (rc={rc}): {err.strip()[:220]}")
    return out


# ── Tareas ─────────────────────────────────────────────────────────────


def new_task(agent_id, prompt, token, title="bateria"):
    return must("POST", "/tasks", token, {"agent_id": agent_id, "title": title, "prompt": prompt}, expect=(200, 201))


def wait_task(task_id, token, timeout=600):
    t0 = time.time()
    task = {}
    while time.time() - t0 < timeout:
        _, task = req("GET", f"/tasks/{task_id}", token)
        if isinstance(task, dict) and task.get("status") in TERMINAL:
            return task
        time.sleep(3)
    raise Fail(f"task {task_id} sin terminar en {timeout}s (estado: {task.get('status') if isinstance(task, dict) else task})")


def task_says(agent_id, prompt, token, needle="SMOKEOK", timeout=600):
    t = wait_task(new_task(agent_id, prompt, token)["id"], token, timeout)
    text = (t.get("response") or t.get("error_message") or "")
    if t["status"] != "completed" or needle not in text:
        raise Fail(f"status={t['status']} resp={text[:160]!r}")
    return f"status={t['status']} resp={text[:40]!r}"


def parse_ts(value):
    return datetime_from(value)


def datetime_from(value):
    from datetime import datetime

    if not value:
        return None
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()


# ── A. Infra ───────────────────────────────────────────────────────────


def a1_containers():
    out = docker("ps", "--format", "{{.Names}}|{{.Status}}")
    rows = dict(line.split("|", 1) for line in out.strip().splitlines() if "|" in line)
    problems = []
    for key, want_healthy in (("backend", True), ("frontend", False), ("runtime-runner", True), ("runtime-egress", True), ("postgres", True)):
        name = next((n for n in rows if n.endswith(key)), None)
        if not name:
            problems.append(f"{key}: no está arriba")
        elif "Up" not in rows[name]:
            problems.append(f"{key}: {rows[name]}")
        elif want_healthy and "(healthy)" not in rows[name]:
            problems.append(f"{key}: {rows[name]}")
    if problems:
        raise Fail("; ".join(problems) + " | seen=" + ",".join(sorted(rows)))
    return f"{len(rows)} contenedores Up, core healthy"


def a2_public_settings():
    d = must("GET", "/settings/public", base=API)
    version = open(os.path.join(REPO, "VERSION")).read().strip()
    if d.get("app_version") != version:
        raise Fail(f"app_version={d.get('app_version')} != VERSION={version}")
    return f"app_version={d['app_version']}"


def a3_frontend():
    status, html = req("GET", "/", base=FRONT)
    if status != 200 or "<html" not in str(html).lower():
        raise Fail(f"/ → HTTP {status}")
    return "V1 index 200"


def a4_frontend_v2():
    status, html = req("GET", "/v2", base=FRONT)
    if status != 200 or "<html" not in str(html).lower():
        raise Fail(f"/v2 → HTTP {status}")
    return "ruta V2 200 (SPA)"


def a5_widget():
    status, js = req("GET", "/api/public/chat/widget.js", base=BASE)
    if status != 200 or "function" not in str(js):
        raise Fail(f"widget.js → HTTP {status}")
    return "widget.js 200"


# ── B. Auth ────────────────────────────────────────────────────────────


def b2_bad_password():
    status, _ = req("POST", "/auth/login", body={"username": ADMIN_USER, "password": "definitivamente-incorrecta"})
    if status != 401:
        raise Fail(f"esperaba 401, vino {status}")
    return "401"


def b3_rbac():
    user = must("POST", "/users", CTX["admin"], {"username": f"bat_user_{RUN}", "display_name": "Battery User", "password": "Bat-User-2026!x", "role": "user"}, expect=(200, 201))
    CTX["user_id"] = user["id"]
    tok = login(f"bat_user_{RUN}", "Bat-User-2026!x")
    CTX["user_token"] = tok
    status, _ = req("GET", "/secrets", tok)
    status2, _ = req("GET", "/admin/bot-channels", tok)
    if status != 403 or status2 != 403:
        raise Fail(f"/secrets→{status} /admin/bot-channels→{status2} (esperaba 403/403)")
    return "usuario no-admin: endpoints admin → 403"


def audit_items(token):
    d = must("GET", "/audit?limit=200", token)
    return d.get("items", []) if isinstance(d, dict) else d


def b4_audit():
    d = audit_items(CTX["admin"])
    if not d:
        raise Fail("auditoría vacía")
    return f"{len(d)} entradas de auditoría (ej: {d[0].get('action')})"


# ── C. Core ────────────────────────────────────────────────────────────


def c1_secret():
    must("POST", "/secrets", CTX["admin"], {"name": CTX["secret"], "value": PUGET_KEY}, expect=(200, 201))
    names = [s["name"] for s in must("GET", "/secrets", CTX["admin"])]
    if CTX["secret"] not in names:
        raise Fail("el secret no aparece en el listado")
    return "secret puget creado y listado"


def c2_providers():
    provs = {p["slug"]: p for p in must("GET", "/providers", CTX["admin"])}
    if "puget" not in provs or "zai" not in provs:
        raise Fail(f"faltan providers: puget={('puget' in provs)} zai={('zai' in provs)}")
    if not any(m.startswith("glm-") for m in provs["zai"].get("available_models") or []):
        raise Fail("zai sin modelos glm")
    r = must("PUT", "/providers/puget", CTX["admin"], {"available_models": [MODEL, "qwen3.6-35b-a3b"]})
    if r["available_models"][0] != MODEL:
        raise Fail("PUT providers no aplicó")
    return f"{len(provs)} providers; zai con {len(provs['zai']['available_models'])} glm; PUT ok"


def make_agent(name, policy_id=None, profile="technical", key_ref=None):
    # Un agente creado por API nace "stopped" y el dispatcher solo atiende a
    # agentes "running": hay que arrancarlo explícitamente.
    agent = must(
        "POST",
        "/agents",
        CTX["admin"],
        {
            "node_id": CTX["node_id"],
            "name": name,
            "slug": f"{name.lower()}-{RUN}",
            "runtime_profile": profile,
            "provider": "openai-codex",
            "model": MODEL,
            "use_provider_default": False,
            "api_key_ref": key_ref or CTX["secret"],
            "base_url": PUGET_URL,
            "permission_policy_id": policy_id,
        },
        expect=(200, 201),
    )
    start_agent(agent["id"])
    return agent


def start_agent(agent_id):
    must("POST", f"/agents/{agent_id}/start", CTX["admin"], expect=(200, 201, 202))
    t0 = time.time()
    while time.time() - t0 < 180:
        _, got = req("GET", f"/agents/{agent_id}", CTX["admin"])
        if isinstance(got, dict) and got.get("status") == "running":
            return
        time.sleep(2)
    raise Fail(f"el agente {agent_id[:8]} no llegó a running en 180s (status={got.get('status') if isinstance(got, dict) else got})")


def c3_agent_crud():
    a = make_agent(f"Bat A {RUN}")
    CTX["agent_a"] = a["id"]
    got = must("GET", f"/agents/{a['id']}", CTX["admin"])
    if got["model"] != MODEL or got["base_url"] != PUGET_URL:
        raise Fail(f"modelo/base mal persistidos: {got['model']} {got['base_url']}")
    upd = must("PUT", f"/agents/{a['id']}", CTX["admin"], {"description": "agente de batería"})
    if upd.get("description") != "agente de batería":
        raise Fail("PUT agent no persistió")
    names = [x["id"] for x in must("GET", "/agents", CTX["admin"])]
    if a["id"] not in names:
        raise Fail("no aparece en el listado")
    return f"create/get/update/list ok ({a['name']}, {got['runtime_profile']})"


def c4_policy():
    pol = must("POST", "/permission-policies", CTX["admin"], {"name": f"Bat DenyAll {RUN}", "description": "batería", "network_rules": {"deny_all": True, "allow_domains": ["example.com"]}}, expect=(200, 201))
    CTX["policy_id"] = pol["id"]
    b = make_agent(f"Bat B {RUN}", policy_id=pol["id"])
    CTX["agent_b"] = b["id"]
    got = must("GET", f"/agents/{b['id']}", CTX["admin"])
    if got.get("permission_policy_id") != pol["id"]:
        raise Fail(f"policy no asignada: {got.get('permission_policy_id')}")
    must("PUT", f"/permission-policies/{pol['id']}", CTX["admin"], {"description": "batería editada"})
    return "policy deny_all+example.com creada, asignada y editada"


def c5_schedule():
    s = must("POST", "/scheduled-tasks", CTX["admin"], {"agent_id": CTX["agent_a"], "name": f"bat cron {RUN}", "cron_expression": "0 3 1 1 *", "prompt": "Responde solo: SMOKEOK", "enabled": False}, expect=(200, 201))
    items = must("GET", "/scheduled-tasks", CTX["admin"])
    if s["id"] not in [x["id"] for x in items]:
        raise Fail("no aparece en listado")
    must("PUT", f"/scheduled-tasks/{s['id']}", CTX["admin"], {"name": "bat cron editado"})
    items = must("GET", "/scheduled-tasks", CTX["admin"])
    if not any(item["id"] == s["id"] and item["name"] == "bat cron editado" for item in items):
        raise Fail("el cambio de nombre no se guardó")
    must("DELETE", f"/scheduled-tasks/{s['id']}", CTX["admin"])
    return "create/list/put/relectura/delete ok"


def c6_ssh_dest():
    d = must("POST", "/ssh-destinations", CTX["admin"], {"name": f"bat ssh {RUN}", "host": "10.0.0.1", "listen_port": 22222}, expect=(200, 201))
    items = must("GET", "/ssh-destinations", CTX["admin"])
    if d["id"] not in [x["id"] for x in items]:
        raise Fail("no aparece en listado")
    status, _ = req("POST", "/ssh-destinations", CTX["admin"], {"name": "puerto bajo", "host": "10.0.0.1", "listen_port": 2222})
    if status != 422:
        raise Fail(f"puerto <20000 aceptado → {status}")
    must("DELETE", f"/ssh-destinations/{d['id']}", CTX["admin"])
    return "create/list/delete ok; puerto <20000 → 422"


def c7_cloud():
    p = must("POST", "/cloud/platforms", CTX["admin"], {"name": f"Bat Cloud {RUN}", "api_url": "https://127.0.0.1:9/delete-me", "insecure_tls": True}, expect=(200, 201))
    items = must("GET", "/cloud/platforms", CTX["admin"])
    if p["id"] not in [x["id"] for x in items]:
        raise Fail("no aparece en listado")
    must("DELETE", f"/cloud/platforms/{p['id']}", CTX["admin"])
    return "create/list/delete ok"


# ── D. Runtime ─────────────────────────────────────────────────────────


def d1_task_llm():
    return task_says(CTX["agent_a"], "Responde solo: SMOKEOK", CTX["admin"])


def d2_parallel():
    for suffix in "CD":
        CTX[f"agent_{suffix.lower()}"] = make_agent(f"Bat {suffix} {RUN}")["id"]
    agents = [CTX["agent_a"], CTX["agent_b"], CTX["agent_c"], CTX["agent_d"]]
    ids = [new_task(a, "Cuenta del 1 al 120 en una sola línea y luego responde SMOKEOK al final.", CTX["admin"], "paralelo")["id"] for a in agents]
    done = [wait_task(i, CTX["admin"], 900) for i in ids]
    bad = [t["status"] for t in done if t["status"] != "completed"]
    if bad:
        raise Fail(f"estados: {bad}")
    spans = [(parse_ts(t["started_at"]), parse_ts(t["completed_at"])) for t in done]
    peak = max(sum(1 for s, e in spans if s <= mid < e) for mid, _ in spans)
    if peak < 3:
        raise Fail(f"solo {peak} tareas solapadas: {spans}")
    return f"4 agentes: 4/4 completed, pico de solapamiento={peak}"


def d3_serial():
    ids = [new_task(CTX["agent_a"], "Responde solo: SMOKEOK", CTX["admin"], "serie")["id"] for _ in range(3)]
    done = [wait_task(i, CTX["admin"], 900) for i in ids]
    if any(t["status"] != "completed" for t in done):
        raise Fail(f"estados: {[t['status'] for t in done]}")
    spans = sorted((parse_ts(t["started_at"]), parse_ts(t["completed_at"])) for t in done)
    overlap = [i for i in range(len(spans) - 1) if spans[i][1] > spans[i + 1][0] + 0.5]
    if overlap:
        raise Fail(f"tareas del mismo agente solapadas: {spans}")
    return "3 tareas mismo agente: serial, sin solape"


def find_container(prefix, timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        names = docker("ps", "--format", "{{.Names}}").split()
        hit = [n for n in names if n.startswith(prefix)]
        if hit:
            return hit[0]
        time.sleep(2)
    raise Fail(f"ningún contenedor {prefix}* en {timeout}s")


def d4_deny_all_egress():
    tid = new_task(CTX["agent_b"], "Escribe un ensayo larguísimo (5000 palabras) sobre la historia del imperio romano, sin resumir.", CTX["admin"], "denyall-largo")["id"]
    run = find_container("hq-run-")
    egress = find_container("hq-egress-")
    allow = docker("inspect", egress, "--format", "{{json .Config.Env}}")
    if PUGET_HOST not in allow or "example.com" not in allow:
        raise Fail(f"allowlist del egress incompleta: {allow[:200]}")
    env = docker("inspect", run, "--format", "{{json .Config.Env}}")

    def via_proxy(url):
        rc, out, err = docker_raw("exec", run, "curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-x", "http://runtime-egress:3128", "--max-time", "10", url)
        code = out.strip()
        if not code.isdigit():
            raise Fail(f"curl vía proxy sin código HTTP (rc={rc}): {err.strip()[:160]}")
        return code

    llm, allowed, denied = via_proxy(f"https://{PUGET_HOST}/v1/models"), via_proxy("https://example.com"), via_proxy("https://www.google.com")
    task = wait_task(tid, CTX["admin"], 900)
    if "HTTPS_PROXY" not in env:
        raise Fail("el contenedor de ejecución no tiene HTTPS_PROXY")
    if llm == "000" or allowed != "200" or denied != "000":
        raise Fail(f"llm={llm} permitido={allowed} denegado={denied}")
    if task["status"] != "completed":
        raise Fail(f"la tarea terminó {task['status']}: {(task.get('error_message') or '')[:120]}")
    return f"LLM={llm} example.com={allowed} google={denied}; tarea completed; allowlist ok"


def d5_recovery():
    tid = new_task(CTX["agent_c"], "Escribe un ensayo larguísimo (6000 palabras) sobre la historia de la navegación, sin resumir.", CTX["admin"], "recovery")["id"]
    t0 = time.time()
    while time.time() - t0 < 120:
        _, t = req("GET", f"/tasks/{tid}", CTX["admin"])
        if t.get("status") == "running":
            break
        time.sleep(2)
    else:
        raise Fail("la tarea nunca entró en running")
    docker("restart", "hermeshq-backend", timeout=180)
    t0 = time.time()
    while time.time() - t0 < 300:
        status, _ = req("GET", "/settings/public", base=API, timeout=10)
        if status == 200:
            break
        time.sleep(3)
    else:
        raise Fail("el backend no volvió en 300s")
    task = wait_task(tid, CTX["admin"], 900)
    actions = must("GET", f"/tasks/{tid}/external-actions", CTX["admin"])
    status, _ = req("POST", f"/tasks/{tid}/external-actions/00000000-0000-0000-0000-000000000000/reconcile", CTX["admin"], {"ejecutada": False})
    return f"tras reinicio del backend: tarea={task['status']} en {round(time.time() - t0)}s; external-actions={len(actions)}; reconcile inexistente→{status}"


# ── E. Stack ───────────────────────────────────────────────────────────


ORIGIN = "https://battery.example"
CHAT_H = {"Origin": ORIGIN}


def chat_key(label, **extra):
    extra.setdefault("allowed_domains", ["battery.example"])
    d = must("POST", "/settings/public-chat-keys", CTX["admin"], {"label": label, "agent_id": CTX["agent_a"], **extra}, expect=(200, 201))
    key = d.get("raw_key") or d.get("key") or d.get("api_key")
    if not key:
        raise Fail(f"la respuesta no trae la clave: {list(d)}")
    return d, key


def chat_session(key, headers=None):
    status, d = req("POST", "/public/chat/sessions", headers={"X-Api-Key": key, **CHAT_H, **(headers or {})}, body={})
    return status, d


def chat_send(sid, token, content):
    return chat_sse(f"/public/chat/sessions/{sid}/messages", {"X-Session-Token": token, **CHAT_H}, {"content": content})


def d4b_pi_runtime():
    agente = must(
        "POST",
        "/agents",
        CTX["admin"],
        {
            "node_id": CTX["node_id"],
            "name": "Bat Pi",
            "slug": f"bat-pi-{RUN}",
            "runtime_profile": "standard",
            "runtime_type": "pi",
            "pi_config": {"tools": ["read", "bash", "edit"], "thinking_level": "off", "project_trust": "always"},
            "provider": "openai-codex",
            "model": MODEL,
            "use_provider_default": False,
            "api_key_ref": CTX["secret"],
            "base_url": PUGET_URL,
        },
        expect=(200, 201),
    )
    start_agent(agente["id"])
    return task_says(agente["id"], "Responde únicamente con el texto PI_OK y nada más.", CTX["admin"], needle="PI_OK", timeout=600)


ENSAYO = "Escribe un ensayo larguísimo (5000 palabras) sobre la historia del imperio romano, sin resumir."


def _sonda(contenedor, url):
    # (código de la conexión al proxy, código de la respuesta). 000 = sin respuesta.
    rc, out, err = docker_raw(
        "exec", contenedor, "curl", "-s", "-o", "/dev/null", "-w", "%{http_connect} %{http_code}",
        "-x", "http://runtime-egress:3128", "--max-time", "25", url,
    )
    partes = out.split()
    if len(partes) != 2:
        raise Fail(f"sonda a {url} sin respuesta (rc={rc}): {err.strip()[:160]}")
    return partes[0] if partes[0] != "000" else partes[1]


def _tarea_larga(agent_id, titulo):
    return new_task(agent_id, ENSAYO, CTX["admin"], titulo)["id"]


def _sin_ejecuciones(timeout=900):
    t0 = time.time()
    while time.time() - t0 < timeout:
        vivos = [n for n in docker("ps", "--format", "{{.Names}}").split() if n.startswith(("hq-run-", "hq-egress-"))]
        if not vivos:
            return
        time.sleep(5)
    raise Fail(f"siguen vivas ejecuciones anteriores tras {timeout}s: {vivos[:3]}")


def _red_de(agent_id):
    return must("GET", f"/agents/{agent_id}/effective-permissions", CTX["admin"])["network"]


def n1_egress_api():
    d = must("GET", "/settings/egress", CTX["admin"])
    for clave in ("from_environment", "extras", "effective", "applied"):
        if clave not in d:
            raise Fail(f"falta {clave} en /settings/egress")
    if f".{PUGET_HOST}" not in d["effective"]:
        raise Fail(f"la lista de la instalación no trae el proveedor: {d['effective']}")
    antes = _sonda("hermeshq-backend", "https://example.org/")
    status, _ = req("PUT", "/settings/egress/extras", CTX["admin"], {"extras": ["dominio malo"]})
    if status != 422:
        raise Fail(f"dominio inválido aceptado → HTTP {status}")
    status, _ = req("PUT", "/settings/egress/extras", CTX["admin"], {"extras": [PUGET_HOST]})
    if status != 422:
        raise Fail(f"dominio con y sin punto aceptado → HTTP {status}")
    d2 = must("PUT", "/settings/egress/extras", CTX["admin"], {"extras": [*d["extras"], ".example.org"]})
    if d2.get("applied") is not True or ".example.org" not in d2["effective"]:
        raise Fail(f"no quedó en la lista: {d2}")
    con = _sonda("hermeshq-backend", "https://example.org/")
    must("PUT", "/settings/egress/extras", CTX["admin"], {"extras": d["extras"]})
    sin = _sonda("hermeshq-backend", "https://example.org/")
    if (antes, con, sin) != ("403", "200", "403"):
        raise Fail(f"antes={antes} añadido={con} quitado={sin}")
    return f"antes={antes} añadido={con} quitado={sin}; dominio inválido y duplicado rechazados"


def n2_red_abierta():
    pol = must(
        "POST",
        "/permission-policies",
        CTX["admin"],
        {"name": f"Bat Abierta {RUN}", "description": "batería", "network_rules": {"deny_all": False, "deny_domains": [".example.com"]}},
    )
    CTX["policy_abierta"] = pol["id"]
    agente = make_agent(f"Bat N {RUN}", profile="standard", policy_id=pol["id"])
    CTX["agent_n"] = agente["id"]
    _sin_ejecuciones()
    tid = _tarea_larga(agente["id"], "red-abierta-largo")
    run = find_container("hq-run-")
    egress = find_container("hq-egress-")
    env = docker("inspect", egress, "--format", "{{json .Config.Env}}")
    if "RUNTIME_EGRESS_MODE=open" not in env or "RUNTIME_EGRESS_DENYLIST=.example.com" not in env:
        raise Fail(f"el proxy privado no está en modo abierto: {env[:220]}")
    abierto, denegado, libre = _sonda(run, "https://example.org/"), _sonda(run, "https://example.com/"), _sonda(run, "https://example.net/")
    local = _sonda(run, "http://10.255.255.254/")
    tarea = wait_task(tid, CTX["admin"], 900)
    if (abierto, denegado, libre, local) != ("200", "403", "200", "403"):
        raise Fail(f"example.org={abierto} example.com={denegado} example.net={libre} red-local={local}")
    if tarea["status"] != "completed":
        raise Fail(f"la tarea terminó {tarea['status']}: {(tarea.get('error_message') or '')[:120]}")
    return f"example.org={abierto} example.com={denegado} example.net={libre} red-local={local}; tarea completed"


def n3_red_cerrada():
    must("PUT", f"/permission-policies/{CTX['policy_abierta']}", CTX["admin"], {"network_rules": {"deny_all": True, "allow_domains": [".example.org"]}})
    _sin_ejecuciones()
    tid = _tarea_larga(CTX["agent_n"], "red-cerrada-largo")
    run = find_container("hq-run-")
    egress = find_container("hq-egress-")
    env = docker("inspect", egress, "--format", "{{json .Config.Env}}")
    if "RUNTIME_EGRESS_MODE=open" in env or ".example.org" not in env or PUGET_HOST not in env:
        raise Fail(f"el proxy privado no refleja la política cerrada: {env[:220]}")
    abierto, denegado, libre = _sonda(run, "https://example.org/"), _sonda(run, "https://example.com/"), _sonda(run, "https://example.net/")
    local = _sonda(run, "http://10.255.255.254/")
    tarea = wait_task(tid, CTX["admin"], 900)
    if (abierto, denegado, libre, local) != ("200", "403", "403", "403"):
        raise Fail(f"example.org={abierto} example.com={denegado} example.net={libre} red-local={local}")
    if tarea["status"] != "completed":
        raise Fail(f"la tarea terminó {tarea['status']}: {(tarea.get('error_message') or '')[:120]}")
    return f"example.org={abierto} example.com={denegado} example.net={libre} red-local={local}; tarea completed"


def n4_efectiva():
    tecnico = _red_de(CTX["agent_a"])
    cerrada = _red_de(CTX["agent_b"])
    estandar = make_agent(f"Bat S {RUN}", profile="standard")
    lista = _red_de(estandar["id"])
    if tecnico["mode"] != "installation" or tecnico["source"] != "installation":
        raise Fail(f"sin política, perfil technical → {tecnico}")
    if lista["mode"] != "installation":
        raise Fail(f"sin política, perfil standard → {lista}")
    if cerrada["mode"] != "closed" or not cerrada["source"].startswith("policy:") or PUGET_HOST not in cerrada["allow_domains"]:
        raise Fail(f"política cerrada → {cerrada}")
    actual = _red_de(CTX["agent_n"])
    if actual["mode"] != "closed" or actual["allow_domains"] != [".example.org", PUGET_HOST]:
        raise Fail(f"tras cerrar la política → {actual}")
    return "sin política=lista de la instalación en cualquier perfil; con política=cerrada con su lista y su modelo"


def n5_probar_permiso():
    con_politica = must("POST", f"/agents/{CTX['agent_n']}/test-permission", CTX["admin"], {"tool": "bash", "input": {"command": "ls -la"}})
    if con_politica.get("allowed") is not True or con_politica.get("tool_loaded") is not False:
        raise Fail(f"terminal sin cargar → {con_politica}")
    lectura = must("POST", f"/agents/{CTX['agent_n']}/test-permission", CTX["admin"], {"tool": "read", "input": {"path": "/workspace/a.txt"}})
    if lectura.get("tool_loaded") is not True:
        raise Fail(f"read debería estar cargada → {lectura}")
    completo = must("POST", f"/agents/{CTX['agent_a']}/test-permission", CTX["admin"], {"tool": "bash", "input": {"command": "ls -la"}})
    if completo.get("tool_loaded") is not True:
        raise Fail(f"acceso completo debería tener terminal → {completo}")
    return "avisa cuando la herramienta no está cargada; la política solo dice si permitiría"


def n6_codigo():
    must("PUT", f"/permission-policies/{CTX['policy_abierta']}", CTX["admin"], {"network_rules": {"deny_all": False, "deny_domains": [".example.com"]}})
    pedido = (
        "Usa execute_code para ejecutar exactamente este Python y pega después su salida literal, sin comentarios:\n"
        "import urllib.request\n"
        "for url in ('https://example.org/', 'https://example.com/'):\n"
        "    try:\n"
        "        print('SONDA', url, urllib.request.urlopen(url, timeout=25).status)\n"
        "    except Exception as e:\n"
        "        print('SONDA', url, 'ERROR', type(e).__name__, getattr(e, 'code', ''))"
    )
    t = wait_task(new_task(CTX["agent_n"], pedido, CTX["admin"], "red-codigo")["id"], CTX["admin"], 900)
    texto = t.get("response") or ""
    denegado = "SONDA https://example.com/ ERROR URLError" in texto
    alcanzado = "SONDA https://example.org/" in texto and "SONDA https://example.org/ ERROR URLError" not in texto
    if t["status"] != "completed" or not denegado or not alcanzado:
        raise Fail(f"status={t['status']} salida={texto[:300]!r} error={(t.get('error_message') or '')[:160]!r}")
    return "execute_code llega a lo permitido y no a lo denegado"


def e1_chat_memory():
    created, CTX["chat_key"] = chat_key(f"bat chat {RUN}")
    CTX["chat_key_id"] = created["id"]
    status, _ = chat_session(CTX["chat_key"], {"Origin": "https://otro-dominio.example"})
    status2, _ = req("POST", "/public/chat/sessions", headers={"X-Api-Key": CTX["chat_key"]}, body={})
    if status != 403 or status2 != 403:
        raise Fail(f"origen ajeno → {status} y sin origen → {status2} (esperaba 403/403)")
    status, s = chat_session(CTX["chat_key"])
    if status != 200 or "session_id" not in s:
        raise Fail(f"sesión → {status}: {str(s)[:160]}")
    CTX.update(sid=s["session_id"], stoken=s["session_token"])
    code, ev = chat_send(CTX["sid"], CTX["stoken"], "Memoriza esta palabra: BATERIA-7731. Responde únicamente: OK")
    if code != 200 or ev.get("type") != "done":
        raise Fail(f"msg1 → {code} {str(ev)[:200]}")
    code, ev = chat_send(CTX["sid"], CTX["stoken"], "¿Qué palabra te pedí memorizar? Responde únicamente la palabra.")
    text = str(ev.get("content") or "")
    if code != 200 or ev.get("type") != "done" or "BATERIA-7731" not in text:
        raise Fail(f"msg2 (memoria) → {code} {ev.get('type')} resp={text[:120]!r}")
    return f"2 turnos; recordó la palabra ({'agent=' + s.get('agent_name', '?')})"


def e2_chat_status_close():
    _, st = req("GET", f"/public/chat/sessions/{CTX['sid']}/status", headers={"X-Api-Key": CTX["chat_key"], "X-Session-Token": CTX["stoken"], **CHAT_H})
    if st.get("message_count") != 4:
        raise Fail(f"message_count={st.get('message_count')} (esperaba 4)")
    status, _ = req("POST", f"/public/chat/sessions/{CTX['sid']}/close", headers={"X-Session-Token": CTX["stoken"], **CHAT_H}, body={"session_token": CTX["stoken"]})
    if status not in (200, 204):
        raise Fail(f"close → {status}")
    _, tr = req("GET", f"/settings/public-chat-keys/{CTX['chat_key_id']}/transcripts", CTX["admin"])
    tr = tr if isinstance(tr, list) else (tr or {}).get("items", [])
    if len(tr) != 1:
        raise Fail(f"transcripciones={len(tr)} (esperaba 1, la de la sesión cerrada)")
    roles = [m.get("role") for m in tr[0].get("messages_json") or []]
    if roles.count("user") != 2 or roles.count("assistant") != 2:
        raise Fail(f"transcripción incompleta: {roles}")
    return f"status count=4, close {status}; transcripción con roles={roles}"


def e3_chat_file():
    code, ev = chat_send(CTX["sid2"], CTX["stoken2"], "Crea un archivo de texto llamado nota.txt cuyo contenido sea exactamente HOLA-BATERIA y entrégamelo como adjunto.")
    atts = ev.get("attachments") or []
    text = str(ev.get("content") or "")
    if code != 200 or ev.get("type") != "done":
        raise Fail(f"→ {code} {ev.get('type')} {str(ev)[:200]}")
    if not atts:
        raise Fail(f"sin adjuntos; respuesta={text[:200]!r}")
    first = atts[0]
    fid = first.get("file_id") or first.get("id")
    status, blob = req("GET", f"/public/chat/sessions/{CTX['sid2']}/attachments/{fid}", headers={"X-Api-Key": CTX["chat_key2"], "X-Session-Token": CTX["stoken2"], **CHAT_H}, timeout=120)
    if status != 200 or b"HOLA-BATERIA" not in (blob if isinstance(blob, bytes) else str(blob).encode()):
        raise Fail(f"descarga de adjunto → {status} {str(blob)[:80]}")
    return f"adjunto {first.get('name') or first.get('filename') or '?'} entregado y descargable ({len(atts)})"


def open_chat(key):
    status, s = chat_session(key)
    if status != 200:
        raise Fail(f"sesión → {status}: {str(s)[:160]}")
    return s


def e4_notifications():
    d = must("GET", "/public/chat/notifications?limit=10", headers={"X-Api-Key": CTX["chat_key"], **CHAT_H})
    return f"{len(d)} notificaciones para el bridge"


def e5_bot_channel():
    c = must("POST", "/admin/bot-channels", CTX["admin"], {"slug": f"bat-teams-{RUN}", "display_name": "Batería Teams", "require_channel_header": True}, expect=(200, 201))
    CTX["channel_id"] = c["id"]
    items = must("GET", "/admin/bot-channels", CTX["admin"])
    if c["id"] not in [x["id"] for x in items]:
        raise Fail("no aparece en listado")
    up = must("PATCH", f"/admin/bot-channels/{c['id']}", CTX["admin"], {"display_name": "Batería Teams 2"})
    status, _ = req("POST", "/admin/bot-channels", CTX["admin"], {"slug": "Slug Invalido", "display_name": "x"})
    if up["display_name"] != "Batería Teams 2" or status != 422:
        raise Fail(f"patch={up['display_name']} slug inválido→{status}")
    return "create/list/patch ok; slug inválido → 422"


def e6_identity():
    i = must("POST", f"/users/{CTX['user_id']}/channel-identities", CTX["admin"], {"bot_channel_id": CTX["channel_id"], "aad_object_id": f"aad-{RUN}"}, expect=(200, 201))
    items = must("GET", f"/users/{CTX['user_id']}/channel-identities", CTX["admin"])
    if i["id"] not in [x["id"] for x in items]:
        raise Fail("no aparece en listado")
    must("DELETE", f"/users/{CTX['user_id']}/channel-identities/{i['id']}", CTX["admin"])
    return "create/list/delete ok"


def e7_channel_bound_key():
    _, key = chat_key(f"bat chat canal {RUN}", bot_channel_id=CTX["channel_id"])
    status, d = chat_session(key)
    if status != 403:
        raise Fail(f"sin X-Bot-Channel esperaba 403, vino {status}: {str(d)[:120]}")
    status, s = chat_session(key, {"X-Bot-Channel": f"bat-teams-{RUN}"})
    if status != 200:
        raise Fail(f"con X-Bot-Channel esperaba 200, vino {status}: {str(s)[:120]}")
    return "clave ligada a canal: sin cabecera 403, con cabecera 200"


def e8_approval_config():
    a = CTX["agent_a"]
    must("PUT", f"/agents/{a}/aprobacion-central", CTX["admin"], {"modo": "activada"})
    got = must("GET", f"/agents/{a}/aprobacion-central", CTX["admin"])
    if got.get("modo") not in ("activada",) and "activada" not in json.dumps(got):
        raise Fail(f"GET no refleja activada: {got}")
    status, _ = req("PUT", f"/agents/{a}/aprobacion-central", CTX["admin"], {"modo": "lo-que-sea"})
    status_bad, body_bad = req("PUT", f"/agents/{a}/aprobacion-central/politica", CTX["admin"], {"politica": {"correo": "activada"}})
    must("PUT", f"/agents/{a}/aprobacion-central/politica", CTX["admin"], {"politica": {"correo.enviar": "bloqueada"}})
    must("PUT", f"/agents/{a}/aprobacion-central", CTX["admin"], {"modo": "heredar"})
    if status != 422 or status_bad != 422:
        raise Fail(f"modo inválido → {status}; política inválida → {status_bad}")
    return f"modo activada→{got.get('modo')}; política correo.enviar=bloqueada ok; modo inválido → 422; política inválida → 422 ({body_bad.get('detail', {}).get('codigo') if isinstance(body_bad, dict) else '?'}); reset heredar"


def e9_approvals_api():
    d = must("GET", "/aprobaciones", CTX["admin"])
    status, _ = req("GET", "/aprobaciones/00000000-0000-0000-0000-000000000000", CTX["admin"])
    status2, _ = req("POST", "/aprobaciones/00000000-0000-0000-0000-000000000000/aprobar", CTX["admin"], {"conversacion_id": "x", "huella": "corta"})
    if status != 404 or status2 not in (404, 422):
        raise Fail(f"inexistente→{status} (esperaba 404); huella corta→{status2} (esperaba 404/422)")
    return f"listado 200 ({len(d)}), inexistente→404, huella inválida→{status2}"


def e10_panel():
    status, html = req("GET", "/aprobaciones/panel", CTX["admin"])
    if status != 200 or "<html" not in str(html).lower():
        raise Fail(f"panel → {status}")
    return "panel de aprobaciones 200"


def e11_bridge_pending():
    status, _ = req("GET", "/public/chat/aprobaciones/pendientes", headers={"X-Api-Key": CTX["chat_key2"], **CHAT_H})
    d = must("GET", f"/public/chat/aprobaciones/pendientes?session_id={CTX['sid2']}&session_token={CTX['stoken2']}", headers={"X-Api-Key": CTX["chat_key2"], **CHAT_H})
    return f"sin sesión → {status}; con sesión → {len(d) if isinstance(d, list) else d} pendientes"


def e12_skill_adopt():
    status, _ = req("POST", f"/skills/agents/{CTX['agent_a']}/adopt?name=no-existe-{RUN}", CTX["admin"])
    if status != 404:
        raise Fail(f"skill inexistente → {status} (esperaba 404)")
    return "skill inexistente → 404"


# ── F. Paridad ─────────────────────────────────────────────────────────


def f1_internal_alive():
    out = []
    for p in ("/internal/agents/self/capability-requests", "/internal/agents/self/background-jobs"):
        status, _ = req("POST", p, None, {})
        if status == 404:
            raise Fail(f"{p} → 404 (feature perdida)")
        out.append(f"{p.rsplit('/', 1)[-1]}→{status}")
    return "; ".join(out)


def f3_enrollment():
    d = must("POST", "/enrollment/enroll", CTX["admin"], {"agent_id": CTX["agent_a"], "device_name": f"bat-device-{RUN}", "os_info": {"os": "linux"}, "guard_fail_mode": "fail-open"}, expect=(200, 201))
    act = must("POST", f"/enrollment/devices/{d['id']}/activate", None, {"os_info": {}}, headers={"X-HermesHQ-Enroll-Token": d["enroll_token"]})
    dtok = act["device_token"]
    CTX["device_token"] = dtok
    status, models = req("GET", "/enrollment/llm/v1/models", dtok)
    ids = [m["id"] for m in models.get("data", [])] if isinstance(models, dict) else []
    if status != 200 or MODEL not in ids:
        raise Fail(f"/models → {status} ids={ids[:6]}")
    code, reply = proxy_chat(dtok, MODEL, "Responde solo: PROXY-OK", 512)
    if "PROXY-OK" not in reply:
        raise Fail(f"proxy {MODEL} → {code} {reply[:120]!r}")
    status, bundle = req("GET", "/enrollment/devices/bundle", dtok, timeout=120)
    declared = (((bundle or {}).get("bundle") or {}).get("agent") or {}).get("custom_provider", {}).get("models") or []
    if status != 200 or MODEL not in declared:
        raise Fail(f"bundle → {status} models={declared[:5]}")
    return f"enroll→activate ok; /models={len(ids)}; bundle declara {len(declared)}; proxy {MODEL} responde"


def proxy_chat(token, model, content, max_tokens):
    _pace()
    h = {"User-Agent": "hq-battery/1.0", "Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": content}], "max_tokens": max_tokens}).encode()
    r = urllib.request.Request(API + "/enrollment/llm/v1/chat/completions", data=body, headers=h, method="POST")
    try:
        with urllib.request.urlopen(r, timeout=180) as resp:
            d = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    if not d.get("choices"):
        return 200, str(d)[:200]
    msg = d["choices"][0]["message"]
    return 200, (msg.get("content") or msg.get("reasoning_content") or "")


def f4_model_routing():
    if not ZAI_KEY:
        raise Fail("ZAI_KEY no definida: no se puede probar el ruteo por modelo")
    must("POST", "/secrets", CTX["admin"], {"name": f"bat-zai-{RUN}", "value": ZAI_KEY}, expect=(200, 201))
    # El catálogo semilla de un install fresco no incluye glm-5.3-flash: se agrega
    # a los modelos del provider (como se hizo en prod) antes de pedir el ruteo.
    provs = {p["slug"]: p for p in must("GET", "/providers", CTX["admin"])}
    models = [m for m in provs["zai"].get("available_models") or [] if m != "glm-5.3-flash"]
    models.append("glm-5.3-flash")
    must("PUT", "/providers/zai", CTX["admin"], {"api_key_ref": f"bat-zai-{RUN}", "available_models": models})
    dtok = CTX["device_token"]
    ids = []
    for _ in range(6):
        _, models = req("GET", "/enrollment/llm/v1/models", dtok, timeout=120)
        ids = [m["id"] for m in models.get("data", [])] if isinstance(models, dict) else []
        if "glm-5.3-flash" in ids:
            break
        time.sleep(20)
    if "glm-5.3-flash" not in ids:
        raise Fail(f"glm-5.3-flash no entra al catálogo operacional: {ids}")
    code, reply = proxy_chat(dtok, "glm-5.3-flash", "Responde solo: ZAI-OK", 2048)
    if "ZAI-OK" not in reply:
        raise Fail(f"proxy glm-5.3-flash → {code} {reply[:160]!r}")
    return f"catálogo={len(ids)} incluye glm-5.3-flash; ruteo a z.ai responde"


def f5_operator_tools():
    path = os.path.join(REPO, "backend", "hermeshq", "plugin_templates", "hermeshq_control", "__init__.py")
    text = open(path, encoding="utf-8").read()
    names = set(part.split('"')[0] for part in text.split('"hq_control_')[1:])
    if len(names) < 48:
        raise Fail(f"solo {len(names)} tools de control")
    return f"{len(names)} tools hq_control_*"




# ── Tablero de trabajo compartido ──────────────────────────────────────


def _board_wait_task(tid, timeout=600):
    t0 = time.time()
    while time.time() - t0 < timeout:
        _, task = req("GET", f"/board/tasks/{tid}", CTX["admin"])
        if isinstance(task, dict) and task.get("status") in ("done", "failed", "cancelled"):
            return task
        time.sleep(4)
    raise Fail(f"la tarea de tablero {tid} no terminó en {timeout}s")


def b1_board_reparte_y_completa():
    canal, _ = None, None
    _, created = req("POST", "/board/channels", CTX["admin"], {
        "name": "Batería Tablero",
        "agent_ids": [CTX["agent_a"], CTX["agent_c"]],
    })
    if not isinstance(created, dict) or "id" not in created:
        raise Fail(f"crear canal → {created}")
    canal = created["id"]
    CTX["board_channel"] = canal
    tareas = []
    for n in (1, 2, 3):
        _, tarea = req("POST", f"/board/channels/{canal}/tasks", CTX["admin"], {
            "title": f"Tarea tablero {n}",
            "body": f"Responde solo: TABLERO{n}",
        })
        if not isinstance(tarea, dict) or "id" not in tarea:
            raise Fail(f"crear tarea {n} → {tarea}")
        tareas.append(tarea["id"])
    hechas = [_board_wait_task(tid, 900) for tid in tareas]
    estados = [t["status"] for t in hechas]
    if estados != ["done", "done", "done"]:
        raise Fail(f"estados: {estados}")
    for t in hechas:
        posts = [p for p in t.get("posts", []) if p["kind"] == "result"]
        if not posts:
            raise Fail(f"sin post de resultado en #{t['number']}")
    asignaciones = {}
    _, page = req("GET", f"/board/channels/{canal}/tasks", CTX["admin"])
    for item in page.get("items", []):
        if item.get("assigned_agent_name"):
            asignaciones[item["assigned_agent_name"]] = asignaciones.get(item["assigned_agent_name"], 0) + 1
    if len(asignaciones) < 2:
        raise Fail(f"un solo agente tomó todo: {asignaciones}")
    return f"3 tareas done, 2 agentes ({', '.join(asignaciones)}), resultados presentes"


def b2_board_dependencias():
    canal = CTX["board_channel"]
    _, a = req("POST", f"/board/channels/{canal}/tasks", CTX["admin"], {"title": "Dep A", "body": "Responde solo: OK"})
    _, b = req("POST", f"/board/channels/{canal}/tasks", CTX["admin"], {"title": "Dep B", "body": "Responde solo: OK", "depends_on": [a["id"]]})
    if b.get("waiting_for") != [a["number"]]:
        raise Fail(f"B no espera a A: {b.get('waiting_for')}")
    ha = _board_wait_task(a["id"], 900)
    if ha["status"] != "done":
        raise Fail(f"A terminó {ha['status']}")
    hb = _board_wait_task(b["id"], 900)
    if hb["status"] != "done":
        raise Fail(f"B terminó {hb['status']}")
    if hb["waiting_for"]:
        raise Fail(f"B sigue esperando: {hb['waiting_for']}")
    return "A done → B asignada y done"


def b3_board_permisos():
    canal = CTX["board_channel"]
    _, t = req("POST", f"/board/channels/{canal}/tasks", CTX["admin"], {"title": "Permisos", "body": "x"})
    tid = t["id"]
    estado, _ = req("GET", "/board/channels", CTX["user_token"])
    usuario_ve = any(c["id"] == canal for c in (estado if isinstance(estado, list) else []))
    estado403, _ = req("POST", "/board/channels", CTX["user_token"], {"name": "No puedo"})
    if usuario_ve or estado403 != 403:
        raise Fail(f"no miembro ve canales={usuario_ve} o crea={estado403}")
    estado404, _ = req("GET", f"/board/tasks/{tid}", CTX["user_token"])
    if estado404 != 404:
        raise Fail(f"tarea ajena → {estado404} (esperaba 404)")
    posts404, _ = req("POST", f"/board/tasks/{tid}/posts", CTX["user_token"], {"body": "hola"})
    if posts404 != 404:
        raise Fail(f"comentar tarea ajena → {posts404}")
    interna, _ = req("GET", "/internal/control/board/canales", None, {})
    if interna != 401:
        raise Fail(f"endpoint interno sin token → {interna}")
    return "no miembro: canal 403, tarea 404, comentar 404; interno 401"


def b4_board_recuperacion():
    canal = CTX["board_channel"]
    _, t = req("POST", f"/board/channels/{canal}/tasks", CTX["admin"], {
        "title": "Recuperación",
        "body": "Escribe un ensayo largo sobre redes (2000 palabras) directamente como respuesta final, en texto plano. No generes archivos, no uses herramientas y no bloquees la tarea: la respuesta escrita es el resultado.",
    })
    tid = t["id"]
    t0 = time.time()
    while time.time() - t0 < 180:
        _, detalle = req("GET", f"/board/tasks/{tid}", CTX["admin"])
        if detalle.get("status") in ("in_progress", "assigned"):
            break
        time.sleep(3)
    else:
        raise Fail(f"la tarea nunca se asignó (estado={detalle.get('status')})")
    docker("restart", "hermeshq-backend", timeout=180)
    t0 = time.time()
    while time.time() - t0 < 300:
        status, _ = req("GET", "/settings/public", base=BASE, timeout=10)
        if status == 200:
            break
        time.sleep(3)
    else:
        raise Fail("el backend no volvió en 300s")
    tarea = _board_wait_task(tid, 900)
    return f"tras reinicio: {tarea['status']}"


def b5_board_auditoria_y_sin_cambios():
    d = audit_items(CTX["admin"])
    acciones = [x.get("action", "") for x in d]
    if not any(a.startswith("board.") for a in acciones):
        raise Fail("no hay entradas de auditoría del tablero")
    _, canal = req("GET", f"/board/channels/{CTX['board_channel']}", CTX["admin"])
    if canal.get("id") != CTX["board_channel"]:
        raise Fail("el canal no se persistió")
    return f"{sum(1 for a in acciones if a.startswith('board.'))} entradas de auditoría del tablero"


def _dependencias(nodo):
    if isinstance(nodo, dict):
        if isinstance(nodo.get("depende_de"), list):
            yield nodo["depende_de"]
        for valor in nodo.values():
            yield from _dependencias(valor)
    elif isinstance(nodo, list):
        for valor in nodo:
            yield from _dependencias(valor)
    elif isinstance(nodo, str) and nodo[:1] in ("{", "["):
        try:
            yield from _dependencias(json.loads(nodo))
        except ValueError:
            pass


def b6_board_delega_por_numero():
    canal = CTX["board_channel"]
    _, detalle_canal = req("GET", f"/board/channels/{canal}", CTX["admin"])
    slug = detalle_canal["slug"]
    titulo = f"Delegada {RUN}"
    cuerpo = (
        "Tienes que delegar una tarea usando la herramienta hq_board_crear_tarea, y nada más. "
        f'Llámala una sola vez con estos argumentos exactos: canal="{slug}", titulo="{titulo}", '
        f'descripcion="Responde solo: OK", depende_de=["#1"]. En depende_de va el número 1 con '
        "almohadilla, no el id. Después responde solo: DELEGO"
    )
    _, t = req("POST", f"/board/channels/{canal}/tasks", CTX["admin"], {"title": "Delegar por número", "body": cuerpo})
    hecha = _board_wait_task(t["id"], 900)
    if hecha["status"] != "done":
        raise Fail(f"la tarea Delegar terminó {hecha['status']}: {str(hecha.get('result'))[:200]!r}")
    _, page = req("GET", f"/board/channels/{canal}/tasks?limit=100", CTX["admin"])
    delegadas = [x for x in page.get("items", []) if x.get("title") == titulo]
    if len(delegadas) != 1:
        raise Fail(f"el agente no creó «{titulo}» con la tool (hay {len(delegadas)}); resultado={str(hecha.get('result'))[:200]!r}")
    d = delegadas[0]
    if not d.get("created_by_agent_id"):
        raise Fail("la tarea no quedó a nombre del agente")
    if d.get("depends_on") != [1]:
        raise Fail(f"depends_on={d.get('depends_on')} (esperaba [1])")
    ejecucion = next(
        (x for x in must("GET", "/tasks?limit=200", CTX["admin"]) if str(x.get("title") or "").endswith("] Delegar por número")),
        None,
    )
    if ejecucion is None:
        raise Fail("no aparece la ejecución de la tarea Delegar")
    llamadas = (req("GET", f"/tasks/{ejecucion['id']}", CTX["admin"])[1] or {}).get("tool_calls") or []
    texto = json.dumps(llamadas, ensure_ascii=False)
    if "hq_board_crear_tarea" not in texto:
        raise Fail(f"la ejecución no llamó a hq_board_crear_tarea: {texto[:300]}")
    listas = list(_dependencias(llamadas))
    if not any(str(x).lstrip("#").isdigit() for lista in listas for x in lista):
        raise Fail(f"la tool se llamó sin número en depende_de: {listas[:3]}")
    terminada = _board_wait_task(d["id"], 900)
    if terminada["status"] != "done":
        raise Fail(f"la tarea delegada terminó {terminada['status']}")
    return f"tarea #{d['number']} creada por el agente con depends_on=[#1] y completada"


def b7_board_toolset_solo_miembros():
    _, canales = req("GET", "/board/channels", CTX["admin"])
    miembros = set()
    for c in canales:
        _, agentes = req("GET", f"/board/channels/{c['id']}/agents", CTX["admin"])
        miembros.update(a["id"] for a in agentes)
    if not miembros:
        raise Fail("no hay miembros de ningún canal: no se puede evaluar")
    problemas = []
    revisados = 0
    activados = 0
    for a in must("GET", "/agents", CTX["admin"]):
        _, got = req("GET", f"/agents/{a['id']}", CTX["admin"])
        es_miembro = a["id"] in miembros
        en_api = "hermeshq_board" in (got.get("enabled_toolsets") or [])
        ruta = f"{got['workspace_path']}/.hermes/config.yaml"
        seccion = docker(
            "exec", "hermeshq-backend", "sh", "-c", f"sed -n '/^plugins:/,/^[a-z]/p' '{ruta}'"
        )
        en_config = "hermeshq_board" in seccion
        revisados += 1
        activados += en_config
        if not (en_api == en_config == es_miembro):
            problemas.append(f"{got.get('name')}: api={en_api} config={en_config} miembro={es_miembro}")
    if problemas:
        raise Fail("; ".join(problemas))
    return (
        f"{revisados} agentes: el toolset del tablero está en la API y activado en config.yaml "
        f"solo en los {len(miembros)} miembros de canal"
    )


def b8_backend_sin_excepciones():
    r = subprocess.run(["sudo", "docker", "logs", "hermeshq-backend"], capture_output=True, text=True, timeout=120)
    texto = (r.stdout or "") + (r.stderr or "")
    trazas = [
        linea
        for linea in texto.splitlines()
        if linea.startswith("Traceback") or "Unhandled exception" in linea or " 500 Internal Server Error" in linea
    ]
    if trazas:
        raise Fail(f"{len(trazas)} líneas de excepción; primera: {trazas[0][:200]}")
    return "sin trazas, excepciones ni 500 en el log del backend"


def b9_board_chat_del_mismo_agente_a_la_vez():
    en_el_contenedor = docker("exec", "hermeshq-backend", "printenv", "TASK_PARALLEL_LANES").strip()
    if en_el_contenedor != "true":
        raise Fail(f"TASK_PARALLEL_LANES={en_el_contenedor!r} en el contenedor (esperaba 'true')")
    agente = CTX["agent_a"]
    _, creado = req("POST", "/board/channels", CTX["admin"], {"name": f"Batería Paralelo {RUN}", "agent_ids": [agente]})
    if not isinstance(creado, dict) or "id" not in creado:
        raise Fail(f"crear canal paralelo → {creado}")
    _, tarea = req(
        "POST",
        f"/board/channels/{creado['id']}/tasks",
        CTX["admin"],
        {"title": "Ensayo largo", "body": "Escribe un ensayo largo sobre redes (2000 palabras) directamente como respuesta final, en texto plano. No generes archivos, no uses herramientas y no bloquees la tarea: la respuesta escrita es el resultado."},
    )
    if not isinstance(tarea, dict) or "id" not in tarea:
        raise Fail(f"crear tarea larga → {tarea}")
    ejecucion, detalle = None, {}
    t0 = time.time()
    while time.time() - t0 < 240 and ejecucion is None:
        estado, detalle = req("GET", f"/board/tasks/{tarea['id']}", CTX["admin"])
        _, pendientes = req("GET", f"/tasks?agent_id={agente}&limit=20", CTX["admin"])
        if estado == 200 and detalle.get("status") == "in_progress" and isinstance(pendientes, list):
            ejecucion = next((x for x in pendientes if x.get("status") == "running"), None)
        if ejecucion is None:
            time.sleep(2)
    if ejecucion is None:
        raise Fail(f"la tarea de tablero nunca entró en curso (estado={detalle.get('status')})")
    chat = new_task(agente, "Responde solo: SMOKEOK", CTX["admin"], "chat junto al tablero")
    hecho = wait_task(chat["id"], CTX["admin"], 600)
    larga = wait_task(ejecucion["id"], CTX["admin"], 900)
    solapa = parse_ts(hecho["started_at"]) < parse_ts(larga["completed_at"]) and parse_ts(larga["started_at"]) < parse_ts(
        hecho["completed_at"]
    )
    if hecho["status"] != "completed" or larga["status"] != "completed" or not solapa:
        raise Fail(f"chat={hecho['status']} tablero={larga['status']} solapan={solapa}")
    espera = float(parse_ts(hecho["started_at"]) - parse_ts(hecho["queued_at"]))
    return f"el chat arrancó {espera:.0f}s después de encolarse, con la tarea de tablero del mismo agente aún en curso"


def b10_board_agente_de_acceso_completo_conserva_sus_herramientas():
    semilla = f"hermeshq-bateria-{RUN}"
    esperado = hashlib.sha256(semilla.encode()).hexdigest()[:16]
    canal = CTX["board_channel"]
    _, t = req(
        "POST",
        f"/board/channels/{canal}/tasks",
        CTX["admin"],
        {
            "title": "Herramientas intactas",
            "body": (
                "Tienes que usar la herramienta execute_code. Ejecuta en Python: "
                f"import hashlib; hashlib.sha256(b'{semilla}').hexdigest()[:16] "
                "y entrega con hq_board_entregar únicamente ese valor hexadecimal. No lo deduzcas ni lo inventes."
            ),
        },
    )
    if not isinstance(t, dict) or "id" not in t:
        raise Fail(f"crear tarea de herramientas → {t}")
    hecha = _board_wait_task(t["id"], 900)
    resultado = str(hecha.get("result") or "")
    _, tareas = req("GET", f"/tasks?agent_id={hecha.get('assigned_agent_id')}&limit=50", CTX["admin"])
    ejecucion = next(
        (x for x in (tareas if isinstance(tareas, list) else []) if (x.get("metadata") or {}).get("board_task_id") == t["id"]),
        None,
    )
    llamadas = ""
    if ejecucion:
        # el tablero marca la tarea hecha un instante antes de que la ejecución guarde sus llamadas
        for _ in range(20):
            detalle = req("GET", f"/tasks/{ejecucion['id']}", CTX["admin"])[1]
            llamadas = json.dumps((detalle or {}).get("tool_calls") or [], ensure_ascii=False)
            if "execute_code" in llamadas:
                break
            time.sleep(1)
    if hecha["status"] != "done" or esperado not in resultado or "execute_code" not in llamadas:
        raise Fail(
            f"estado={hecha['status']} resultado={resultado[:60]!r} esperaba {esperado} "
            f"execute_code={'sí' if 'execute_code' in llamadas else 'no'}"
        )
    return "el agente technical del canal ejecutó código y entregó el hash correcto"


# ── G. Seguridad (al final: bloquea un usuario) ────────────────────────


def g1_login_throttle():
    name = f"bat_lock_{RUN}"
    must("POST", "/users", CTX["admin"], {"username": name, "display_name": "Lock", "password": "Bat-Lock-2026!x", "role": "user"}, expect=(200, 201))
    seen = []
    for _ in range(12):
        status, body = req("POST", "/auth/login", body={"username": name, "password": "mal"})
        capa = "nginx" if status == 503 else ("app" if status in (429, 403, 423) else None)
        seen.append(status)
        if capa:
            CTX["throttle_layer"] = capa
            break
        time.sleep(0.4)
    if not any(s in (429, 403, 423, 503) for s in seen):
        raise Fail(f"12 intentos fallidos sin throttle: {seen}")
    d = audit_items(CTX["admin"])
    logins = [x for x in d if "login" in str(x.get("action", "")) and name in json.dumps(x)]
    if not logins:
        raise Fail("los intentos fallidos no quedaron en auditoría")
    return f"throttle tras {len(seen)} intentos (HTTP {seen[-1]}, capa {CTX['throttle_layer']}); {len(logins)} entradas de auditoría del usuario"


# ── Main ───────────────────────────────────────────────────────────────


def esperar_al_frontend(segundos=180):
    t0 = time.time()
    while time.time() - t0 < segundos:
        try:
            estado, _ = req("GET", "/settings/public", base=BASE, timeout=5)
            if estado == 200:
                return round(time.time() - t0)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(2)
    return None


def main():
    if not PUGET_KEY:
        print("falta PUGET_KEY", file=sys.stderr)
        return 2
    listo = esperar_al_frontend()
    if listo is None:
        print(f"el frontend no respondió en 180s; sigo igual", flush=True)
    else:
        print(f"frontend atendiendo {listo}s después de empezar", flush=True)
    CTX.update(secret=f"bat-puget-{RUN}", node_id=None)
    plan = [
        ("A1", "contenedores core arriba y healthy", a1_containers),
        ("A2", "settings públicos y versión", a2_public_settings),
        ("A3", "frontend V1 servido", a3_frontend),
        ("A4", "frontend V2 servido", a4_frontend_v2),
        ("A5", "widget de chat servido", a5_widget),
    ]
    for cid, name, fn in plan:
        check(cid, name, fn)

    def b1():
        CTX["admin"] = login()
        return "token emitido"

    check("B1", "login admin", b1)
    if not RESULTS[-1]["ok"]:
        json.dump({"run": RUN, "passed": sum(r["ok"] for r in RESULTS), "failed": 1, "results": RESULTS}, open(REPORT, "w"), indent=1, ensure_ascii=False)
        print("BATERÍA ABORTADA: sin login no tiene sentido seguir (revisar A/B1)", flush=True)
        return 1
    rest = [
        ("B2", "password incorrecto rechazado", b2_bad_password),
        ("B3", "RBAC: no-admin no entra a endpoints admin", b3_rbac),
        ("B4", "auditoría registra acciones", b4_audit),
    ]
    for cid, name, fn in rest:
        check(cid, name, fn)

    def c0():
        nodes = must("GET", "/nodes", CTX["admin"])
        nodes = nodes.get("items", []) if isinstance(nodes, dict) else nodes
        online = [n for n in nodes if n.get("status") == "online"] or nodes
        if not online:
            raise Fail("el install fresco no tiene nodos de ejecución")
        CTX["node_id"] = online[0]["id"]
        agents = must("GET", "/agents", CTX["admin"])
        return f"{len(agents)} agentes iniciales; nodo={online[0].get('name')!r} ({online[0].get('status')})"

    check("C0", "arranque: agentes iniciales y nodo", c0)
    for cid, name, fn in [
        ("C1", "secrets: create/list", c1_secret),
        ("C2", "providers: catálogo + update", c2_providers),
        ("C3", "agentes: create/get/update/list", c3_agent_crud),
        ("C4", "policies: deny_all creada, asignada, editada", c4_policy),
        ("C5", "scheduled tasks: create/list/put/read/delete", c5_schedule),
        ("C6", "ssh-destinations: create/list/delete", c6_ssh_dest),
        ("C7", "cloud platforms: create/list/delete", c7_cloud),
    ]:
        check(cid, name, fn)
    for cid, name, fn in [
        ("D1", "tarea con LLM real", d1_task_llm),
        ("D2", "4 agentes en paralelo", d2_parallel),
        ("D3", "mismo agente: tareas en serie", d3_serial),
        ("D4", "policy deny_all: LLM pasa, dominio no permitido bloqueado", d4_deny_all_egress),
        ("D4b", "agente con runtime Pi arranca y ejecuta una tarea", d4b_pi_runtime),
    ]:
        check(cid, name, fn)
    for cid, name, fn in [
        ("N1", "lista de la instalación: se ve, se edita y aplica en caliente", n1_egress_api),
        ("N2", "red abierta por política: todo internet salvo lo denegado y lo local", n2_red_abierta),
        ("N3", "red cerrada por política: solo lo permitido", n3_red_cerrada),
        ("N4", "el agente muestra su red efectiva y de dónde viene", n4_efectiva),
        ("N5", "Probar permiso avisa si la herramienta no está cargada", n5_probar_permiso),
        ("N6", "execute_code obedece la misma política de red", n6_codigo),
    ]:
        check(cid, name, fn)
    for cid, name, fn in [
        ("E1", "chat público: sesión y memoria entre turnos", e1_chat_memory),
        ("E2", "chat público: status, close y transcripts", e2_chat_status_close),
    ]:
        check(cid, name, fn)

    def e2b():
        _, CTX["chat_key2"] = chat_key(f"bat chat archivos {RUN}")
        s = open_chat(CTX["chat_key2"])
        CTX.update(sid2=s["session_id"], stoken2=s["session_token"])
        return "sesión 2 abierta"

    check("E2b", "chat público: segunda sesión (archivos)", e2b)
    for cid, name, fn in [
        ("E3", "chat público: archivo adjunto entregado y descargable", e3_chat_file),
        ("E4", "chat público: poll de notificaciones del bridge", e4_notifications),
        ("E5", "canales de bot: create/list/patch + validación", e5_bot_channel),
        ("E6", "identidades por canal: create/list/delete", e6_identity),
        ("E7", "clave ligada a canal: cabecera X-Bot-Channel exigida", e7_channel_bound_key),
        ("E8", "aprobación central: modo y política por operación", e8_approval_config),
        ("E9", "aprobaciones: listado y errores", e9_approvals_api),
        ("E10", "aprobaciones: panel web", e10_panel),
        ("E11", "aprobaciones: pendientes del bridge", e11_bridge_pending),
        ("E12", "skills: adoptar una inexistente falla limpio", e12_skill_adopt),
    ]:
        check(cid, name, fn)
    for cid, name, fn in [
        ("F1", "paridad: capability-requests y background-jobs vivos", f1_internal_alive),
    ]:
        check(cid, name, fn)

    def f2():
        d = must("GET", "/enrollment/devices", CTX["admin"])
        return f"{len(d)} dispositivos"

    check("F2", "enrollment: listado de dispositivos", f2)

    def f3():
        out = f3_enrollment()
        return out

    check("F3", "enrollment: enroll→activate→bundle→proxy LLM", f3)
    for cid, name, fn in [
        ("F4", "proxy LLM: catálogo operacional + ruteo glm-5.3-flash a z.ai", f4_model_routing),
        ("F5", "hq-operator: tools de control presentes", f5_operator_tools),
    ]:
        check(cid, name, fn)
    plan_board = [
        ("B1", "tablero: 3 tareas se reparten y completan", b1_board_reparte_y_completa),
        ("B2", "tablero: dependencia B espera a A", b2_board_dependencias),
        ("B3", "tablero: permisos de canal y tarea", b3_board_permisos),
    ]
    for cid, name, fn in plan_board:
        check(cid, name, fn)
    check("B4", "tablero: recuperación tras reinicio del backend", b4_board_recuperacion)
    check("B5", "tablero: auditoría y persistencia", b5_board_auditoria_y_sin_cambios)
    check("B6", "tablero: un agente delega con dependencia indicada por número", b6_board_delega_por_numero)
    check("B7", "tablero: el toolset del tablero solo lo tienen los miembros de un canal", b7_board_toolset_solo_miembros)

    check("B9", "tablero: con los valores por defecto, un chat del mismo agente corre junto a su tarea de tablero", b9_board_chat_del_mismo_agente_a_la_vez)
    check("B10", "tablero: un agente de acceso completo conserva sus herramientas dentro del canal", b10_board_agente_de_acceso_completo_conserva_sus_herramientas)
    check("D5", "cola durable: recuperación tras reinicio del backend", d5_recovery)
    check("G1", "seguridad: throttle de login + auditoría", g1_login_throttle)
    check("B8", "tablero: el log del backend termina sin excepciones ni 500", b8_backend_sin_excepciones)

    passed = sum(1 for r in RESULTS if r["ok"])
    failed = [r for r in RESULTS if not r["ok"]]
    summary = {"run": RUN, "passed": passed, "failed": len(failed), "results": RESULTS}
    json.dump(summary, open(REPORT, "w"), indent=1, ensure_ascii=False)
    print(f"\n==== BATERÍA: {passed} passed / {len(failed)} failed de {len(RESULTS)} ====", flush=True)
    for r in failed:
        print(f"  FAIL {r['id']} {r['name']}: {r['detail'][:300]}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
