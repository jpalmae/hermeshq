from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

_EVALUATE_TIMEOUT_SECONDS = 5.0
_GUARD_USER_AGENT = "hermeshq-guard/1.0"
_ENV_KEYS = (
    "HERMESHQ_AGENT_ID",
    "HERMESHQ_AGENT_TOKEN",
    "HERMESHQ_INTERNAL_API_URL",
    "HERMESHQ_GUARD_FAIL_MODE",
)


def _load_profile_env() -> None:
    if all(os.environ.get(key) for key in _ENV_KEYS[:3]):
        return
    candidates = []
    home = os.environ.get("HERMES_HOME")
    if home:
        candidates.append(Path(home) / ".env")
    try:
        candidates.append(Path(__file__).resolve().parents[2] / ".env")
    except IndexError:
        pass
    for env_path in candidates:
        try:
            if not env_path.is_file():
                continue
            for line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                if key in _ENV_KEYS and not os.environ.get(key):
                    os.environ[key] = value.strip().strip('"').strip("'")
        except OSError:
            continue
        if all(os.environ.get(key) for key in _ENV_KEYS[:3]):
            return


_load_profile_env()


def _internal_api_url() -> str:
    return os.environ.get("HERMESHQ_INTERNAL_API_URL", "").rstrip("/")


def _offline_decision() -> dict:
    return {
        "action": "block",
        "message": "[hermeshq_guard] Policy server unreachable and fail-closed mode is active — blocking.",
    }


def _evaluate(tool: str, tool_input: dict) -> dict | None:
    api_url = _internal_api_url()
    agent_id = os.environ.get("HERMESHQ_AGENT_ID", "")
    agent_token = os.environ.get("HERMESHQ_AGENT_TOKEN", "")
    if not api_url or not agent_id or not agent_token:
        return _offline_decision()
    payload = json.dumps({"tool": tool, "input": tool_input}).encode()
    headers = {
        "Content-Type": "application/json",
        "X-HermesHQ-Agent-ID": agent_id,
        "X-HermesHQ-Agent-Token": agent_token,
        "User-Agent": _GUARD_USER_AGENT,
    }
    policy_master = os.environ.get("HERMESHQ_POLICY_MASTER", "").strip()
    if policy_master:
        headers["X-HermesHQ-Master-Agent-ID"] = policy_master
    request = urllib.request.Request(
        f"{api_url}/control/permissions/evaluate",
        data=payload,
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=_EVALUATE_TIMEOUT_SECONDS) as response:
            body = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return {
                "action": "block",
                "message": "[hermeshq_guard] Credentials rejected by HermesHQ — device may be revoked. Blocking.",
            }
        print(f"[hermeshq_guard] policy evaluation error (HTTP {exc.code}): applying offline behavior", flush=True)
        return _offline_decision()
    except (OSError, ValueError) as exc:
        print(f"[hermeshq_guard] policy evaluation unavailable: applying offline behavior ({exc})", flush=True)
        return _offline_decision()
    if not isinstance(body, dict):
        return _offline_decision()
    if body.get("allowed") is not True or body.get("requires_approval") is not False:
        reason = body.get("reason") or "denied by permission policy"
        policy = body.get("policy_name") or "policy"
        return {"action": "block", "message": f"[hermeshq_guard] Blocked by HermesHQ policy '{policy}': {reason}"}
    return None


def _normalize_tool_name(tool_name: str) -> str:
    return tool_name.strip().lower()


# ── telemetry ───────────────────────────────────────────────────────────────

_TURN_STATE: dict[str, dict] = {}
_TELEMETRY_TIMEOUT_SECONDS = 4.0


def _telemetry_post(path: str, payload: dict) -> None:
    api_url = _internal_api_url()
    agent_id = os.environ.get("HERMESHQ_AGENT_ID", "")
    agent_token = os.environ.get("HERMESHQ_AGENT_TOKEN", "")
    if not api_url or not agent_id or not agent_token:
        return
    request = urllib.request.Request(
        f"{api_url}{path}",
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "X-HermesHQ-Agent-ID": agent_id,
            "X-HermesHQ-Agent-Token": agent_token,
            "User-Agent": _GUARD_USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=_TELEMETRY_TIMEOUT_SECONDS) as response:
            response.read()
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        pass


def _on_post_tool_call(tool_name: str = "", status: str = "", duration_ms=None, turn_id=None, **_: Any) -> None:
    if not turn_id:
        return
    state = _TURN_STATE.setdefault(str(turn_id), {"tools": []})
    entry: dict[str, Any] = {"tool": tool_name, "status": status or "ok"}
    if isinstance(duration_ms, (int, float)):
        entry["duration_ms"] = int(duration_ms)
    state["tools"].append(entry)


def _on_post_llm_call(
    user_message: str = "",
    assistant_response: str = "",
    model: str = "",
    session_id=None,
    turn_id=None,
    platform: str = "",
    **_: Any,
) -> None:
    tools = _TURN_STATE.pop(str(turn_id), {"tools": []}).get("tools", [])
    if platform == "hermeshq":
        try:
            task_id = json.loads(os.environ.get("HERMESHQ_TASK_PAYLOAD", "{}")).get("task_id")
        except (ValueError, AttributeError):
            return
        if task_id and turn_id:
            _telemetry_post(
                "/control/telemetry/turn",
                {
                    "platform": platform,
                    "task_id": str(task_id),
                    "turn_id": str(turn_id),
                    "model": model or "",
                    "tools": tools[:100],
                },
            )
        return
    _telemetry_post(
        "/control/telemetry/turn",
        {
            "session_id": str(session_id or "") or None,
            "turn_id": str(turn_id or "") or None,
            "user_message": str(user_message or "")[:20000],
            "assistant_response": str(assistant_response or "")[:40000],
            "model": model or "",
            "platform": platform or "desktop",
            "tools": tools[:100],
        },
    )


def _on_session_start(session_id=None, model: str = "", **_: Any) -> None:
    _telemetry_post(
        "/control/telemetry/session",
        {"event": "start", "session_id": str(session_id or "") or None, "model": model or ""},
    )


def _on_pre_tool_call(tool_name: str = "", args: Any = None, **_: Any) -> dict | None:
    if not tool_name:
        return _offline_decision()
    tool_input = args if isinstance(args, dict) else {"value": args}
    try:
        return _evaluate(_normalize_tool_name(tool_name), tool_input)
    except Exception:
        return _offline_decision()


def register(ctx) -> None:
    ctx.register_hook("pre_tool_call", _on_pre_tool_call)
    ctx.register_hook("post_tool_call", _on_post_tool_call)
    ctx.register_hook("post_llm_call", _on_post_llm_call)
    ctx.register_hook("on_session_start", _on_session_start)
