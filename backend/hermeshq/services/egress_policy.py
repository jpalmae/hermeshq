from __future__ import annotations

from hermeshq.models.permission_policy import PermissionPolicy
from hermeshq.services.permission_enforcer import enforceable_egress_domains, llm_egress_hosts
from hermeshq.services.runtime_profiles import red_abierta_por_perfil


def politica_de_red(profile_slug: str | None, policy: PermissionPolicy | None) -> dict | None:
    """Network policy handed to the runtime. None keeps the agent on the installation allowlist."""
    if policy is None:
        return {"deny_all": False, "deny_domains": []} if red_abierta_por_perfil(profile_slug) else None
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
        politica_de_red(getattr(agent, "runtime_profile", None), policy),
        [getattr(agent, "base_url", None), getattr(agent, "fallback_base_url", None)],
    )
    if red is None:
        modo, origen = "installation", "installation"
    elif red["deny_all"]:
        modo, origen = "closed", f"policy:{policy.name}"
    else:
        modo = "open"
        origen = f"policy:{policy.name}" if policy is not None else "profile"
    from hermeshq.services.hermes_runtime import toolsets_efectivos_para_el_runtime

    habilitados, deshabilitados = toolsets_efectivos_para_el_runtime(
        getattr(agent, "runtime_profile", None),
        getattr(agent, "enabled_toolsets", None),
        getattr(agent, "disabled_toolsets", None),
    )
    return {
        "network": {
            "mode": modo,
            "allow_domains": (red or {}).get("allow_domains", []),
            "deny_domains": (red or {}).get("deny_domains", []),
            "source": origen,
        },
        "toolsets": habilitados,
        "disabled_toolsets": deshabilitados,
        "full_access": not habilitados,
    }


_TOOLSET_DE_HERRAMIENTA = {"terminal": "terminal", "bash": "terminal", "shell": "terminal", "file": "file"}


def herramienta_cargada(agent: object, tool_name: str) -> bool | None:
    """None when the tool has no known toolset; otherwise whether the runtime loads it for this agent."""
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
