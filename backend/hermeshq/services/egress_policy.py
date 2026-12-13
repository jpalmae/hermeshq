from __future__ import annotations

from hermeshq.models.permission_policy import PermissionPolicy
from hermeshq.services.permission_enforcer import enforceable_egress_domains, llm_egress_hosts


def politica_de_red(policy: PermissionPolicy | None) -> dict | None:
    """Network policy handed to the runtime. Without a policy the agent stays on the installation
    allowlist, whatever its runtime profile: the network only opens when a policy says so."""
    if policy is None:
        return None
    rules = policy.network_rules or {}
    if rules.get("deny_all"):
        return {"deny_all": True, "allow_domains": enforceable_egress_domains(rules.get("allow_domains"))}
    return {"deny_all": False, "deny_domains": enforceable_egress_domains(rules.get("deny_domains"))}


def asegurar_hosts_del_modelo(network_policy: dict | None, base_urls: list) -> dict | None:
    """An agent must always reach its own model endpoint, whatever its policy says."""
    if network_policy is None:
        return None
    hosts = llm_egress_hosts(base_urls)
    if network_policy["deny_all"]:
        allow = network_policy["allow_domains"]
        for host in hosts:
            if host not in allow:
                allow.append(host)
    else:
        network_policy["deny_domains"] = [item for item in network_policy["deny_domains"] if item not in hosts]
    return network_policy


def permisos_efectivos(agent: object, policy: PermissionPolicy | None) -> dict:
    """What the runtime will really apply to an agent: its network and its loaded toolsets."""
    red = asegurar_hosts_del_modelo(
        politica_de_red(policy), [getattr(agent, "base_url", None), getattr(agent, "fallback_base_url", None)]
    )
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
        "file" if tool_name.strip().lower() in {"read", "write", "edit", "grep", "find", "ls"} else None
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
