from __future__ import annotations

import hashlib
import json
from ipaddress import ip_address

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.models.agent import Agent
from hermeshq.models.permission_policy import PermissionPolicy
from hermeshq.models.provider import ProviderDefinition
from hermeshq.schemas.permission_policy import PermissionTestRequest, PermissionTestResult
from hermeshq.services.egress_allowlist import domain_allowed, effective_allowlist, normalizar_dominios_de_lista
from hermeshq.services.permission_enforcer import (
    PermissionEnforcer,
    PolicyConfigurationError,
    destination_allowed,
    enforceable_egress_domains,
    llm_egress_hosts,
    network_command_hosts,
)
from hermeshq.services.policy_store import policy_ids
from hermeshq.services.provider_catalog import normalize_runtime_provider


async def network_revision(db: AsyncSession, agent: Agent) -> str:
    try:
        ids = policy_ids(agent.permission_policy_id, agent.permission_policy_ids)
    except ValueError:
        return "invalid"
    rows = await db.execute(
        select(PermissionPolicy.id, PermissionPolicy.updated_at, PermissionPolicy.network_rules)
        .where(PermissionPolicy.id.in_(ids))
        .order_by(PermissionPolicy.id)
    )
    rules = [tuple(row) for row in rows]
    installation = [] if any("deny_all" in (row[2] or {}) for row in rules) else sorted(await effective_allowlist(db))
    values = (ids, rules, installation, await model_urls(db, agent))
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()


async def model_urls(db: AsyncSession, agent: Agent) -> list[str | None]:
    url = (agent.base_url or "").strip()
    if not url and agent.runtime_type == "pi":
        url = "https://api.openai.com/v1"
    if not url and agent.provider:
        provider = await db.get(ProviderDefinition, agent.provider)
        if provider:
            url = provider.base_url or ""
    if not url and normalize_runtime_provider(agent.provider) == "openai-codex" and agent.api_key_ref:
        url = "https://api.openai.com/v1"
    return [url, agent.fallback_base_url]


async def effective_settings(db: AsyncSession, enforcer: PermissionEnforcer, agent: Agent) -> dict:
    try:
        policy = await enforcer.get_policy(agent)
    except PolicyConfigurationError as exc:
        return {
            "network": {"mode": "closed", "source": "invalid", "allow_domains": [], "deny_domains": []},
            "policy_error": str(exc),
            "toolsets": [],
            "disabled_toolsets": [],
            "full_access": False,
        }
    result = permisos_efectivos(agent, policy, await model_urls(db, agent))
    network = result["network"]
    if network["mode"] == "installation":
        network["allow_domains"] = await effective_allowlist(db)
        result["blocked_model_hosts"] = [
            host for host in result["model_hosts"] if not domain_allowed(host, network["allow_domains"])
        ]
    result["revision"] = await network_revision(db, agent)
    return result


def destination_result(host: str, network: dict) -> PermissionTestResult:
    try:
        domain = normalizar_dominios_de_lista([host])[0]
        if domain.startswith("."):
            raise ValueError
    except ValueError:
        return PermissionTestResult(allowed=False, indeterminate=True, reason="Invalid host")
    try:
        address = ip_address(domain)
    except ValueError:
        address = None
    if (address and not address.is_global) or domain.endswith((".localhost", ".local")):
        return PermissionTestResult(allowed=False, reason="Private destination")
    rules = {**network, "deny_all": network["mode"] != "open"}
    allowed = destination_allowed(domain, rules)
    return PermissionTestResult(
        allowed=allowed,
        policy_name=network["source"],
        reason="Matched network policy" if allowed else "Destination denied by network policy",
    )


async def simulate_permission(
    db: AsyncSession, enforcer: PermissionEnforcer, agent: Agent, payload: PermissionTestRequest
) -> PermissionTestResult:
    tool = payload.tool.strip().lower()
    if tool == "network":
        settings = await effective_settings(db, enforcer, agent)
        if settings.get("policy_error"):
            return PermissionTestResult(allowed=False, reason=settings["policy_error"])
        return destination_result(payload.input.get("host", ""), settings["network"])
    return await evaluate_operation(db, enforcer, agent, payload)


async def evaluate_operation(
    db: AsyncSession,
    enforcer: PermissionEnforcer,
    agent: Agent,
    payload: PermissionTestRequest,
    master_agent: Agent | None = None,
) -> PermissionTestResult:
    tool = payload.tool.strip().lower()
    decision = await enforcer.evaluate(agent, tool, payload.input, master_agent=master_agent)
    decision = enforcer.apply_runtime_approval(decision, agent.approval_mode)
    loaded = herramienta_cargada(agent, tool)
    if tool in {"bash", "shell", "terminal"} and not decision.requires_approval:
        hosts = network_command_hosts(str(payload.input.get("command") or ""))
        if hosts == set():
            return PermissionTestResult(
                allowed=False, indeterminate=True, reason="Unknown destination", tool_loaded=loaded
            )
        if hosts and decision.allowed:
            settings = await effective_settings(db, enforcer, agent)
            if settings.get("policy_error"):
                return PermissionTestResult(allowed=False, reason=settings["policy_error"])
            for host in sorted(hosts):
                result = destination_result(host, settings["network"])
                if not result.allowed:
                    return result.model_copy(update={"tool_loaded": loaded})
    return PermissionTestResult(
        allowed=decision.allowed,
        reason=decision.reason,
        policy_name=decision.policy_name,
        requires_approval=decision.requires_approval,
        tool_loaded=loaded,
    )


def politica_de_red(policy: PermissionPolicy | None) -> dict | None:
    """Network policy handed to the runtime. Without a policy the agent stays on the installation
    allowlist, whatever its runtime profile: the network only opens when a policy says so."""
    if policy is None:
        return None
    rules = policy.network_rules or {}
    if "deny_all" not in rules:
        return None
    deny = enforceable_egress_domains(rules.get("deny_domains"))
    if rules.get("deny_all"):
        result = {"deny_all": True, "allow_domains": enforceable_egress_domains(rules.get("allow_domains"))}
        if deny:
            result["deny_domains"] = deny
        return result
    return {"deny_all": False, "deny_domains": deny}


def asegurar_hosts_del_modelo(network_policy: dict | None, base_urls: list) -> dict | None:
    if network_policy is None:
        return None
    hosts = llm_egress_hosts(base_urls)
    if network_policy["deny_all"]:
        allow = network_policy["allow_domains"]
        for host in hosts:
            if not domain_allowed(host, allow) and not domain_allowed(host, network_policy.get("deny_domains", [])):
                allow.append(host)
    return network_policy


def permisos_efectivos(agent: object, policy: PermissionPolicy | None, base_urls: list | None = None) -> dict:
    """What the runtime will really apply to an agent: its network and its loaded toolsets."""
    urls = base_urls or [getattr(agent, "base_url", None), getattr(agent, "fallback_base_url", None)]
    red = asegurar_hosts_del_modelo(politica_de_red(policy), urls)
    if red is None:
        modo, origen = "installation", "installation"
    elif red["deny_all"]:
        modo, origen = "closed", f"policy:{policy.name}"
    else:
        modo, origen = "open", f"policy:{policy.name}"
    from hermeshq.services.hermes_runtime import toolsets_efectivos_para_el_runtime

    habilitados, deshabilitados = toolsets_efectivos_para_el_runtime(
        getattr(agent, "runtime_profile", None),
        getattr(agent, "enabled_toolsets", None),
        getattr(agent, "disabled_toolsets", None),
    )
    is_pi = getattr(agent, "runtime_type", None) == "pi"
    if is_pi:
        habilitados = (getattr(agent, "pi_config", None) or {}).get("tools", ["read", "bash", "edit"])
        deshabilitados = []
    return {
        "model_hosts": llm_egress_hosts(urls),
        "blocked_model_hosts": [
            host for host in llm_egress_hosts(urls) if domain_allowed(host, (red or {}).get("deny_domains", []))
        ],
        "network": {
            "mode": modo,
            "allow_domains": (red or {}).get("allow_domains", []),
            "deny_domains": (red or {}).get("deny_domains", []),
            "source": origen,
        },
        "toolsets": habilitados,
        "disabled_toolsets": deshabilitados,
        "full_access": not is_pi and not habilitados,
    }


_TOOLSET_DE_HERRAMIENTA = {"terminal": "terminal", "bash": "terminal", "shell": "terminal", "file": "file"}


def herramienta_cargada(agent: object, tool_name: str) -> bool | None:
    """None when the tool has no known toolset; otherwise whether the runtime loads it for this agent."""
    if getattr(agent, "runtime_type", None) == "pi":
        return tool_name.strip().lower() in (getattr(agent, "pi_config", None) or {}).get(
            "tools", ["read", "bash", "edit"]
        )
    toolset = _TOOLSET_DE_HERRAMIENTA.get(tool_name.strip().lower()) or (
        "file"
        if tool_name.strip().lower()
        in {"read", "write", "edit", "grep", "find", "ls", "read_file", "write_file", "patch", "search_files"}
        else None
    )
    if toolset is None:
        return None
    from hermeshq.services.hermes_runtime import toolsets_efectivos_para_el_runtime

    deshabilitados = set(getattr(agent, "disabled_toolsets", None) or [])
    habilitados = toolsets_efectivos_para_el_runtime(
        getattr(agent, "runtime_profile", None),
        getattr(agent, "enabled_toolsets", None),
        getattr(agent, "disabled_toolsets", None),
    )[0]
    if toolset in deshabilitados:
        return False
    return not habilitados or toolset in habilitados
