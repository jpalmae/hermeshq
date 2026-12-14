from __future__ import annotations

import fnmatch
import posixpath
import re
from dataclasses import dataclass, replace

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from hermeshq.models.agent import Agent
from hermeshq.models.permission_policy import PermissionPolicy
from hermeshq.services.egress_allowlist import domain_allowed
from hermeshq.services.policy_store import policy_ids

_FILE_TOOLS = {
    "read",
    "write",
    "edit",
    "file",
    "grep",
    "find",
    "ls",
    "read_file",
    "write_file",
    "patch",
    "search_files",
}
_SHELL_TOOLS = {"bash", "shell", "terminal"}
_DELEGATION_TOOLS = {"delegate_task", "hq_delegate_task", "delegate", "handoff"}


def _is_delegation_tool(tool_name: str) -> bool:
    normalized = tool_name.strip().lower()
    return normalized in _DELEGATION_TOOLS


_NETWORK_COMMAND_RE = re.compile(
    r"(?:^|[\s;&|(])(?:[A-Za-z0-9_./@+-]+/)?(?:curl|wget|nc|ncat|netcat|ssh|scp|sftp|ftp|telnet)(?:\s|$)"
    r"|(?:^|[\s;&|(])(?:[A-Za-z0-9_./@+-]+/)?git\s+(?:clone|fetch|pull|push|ls-remote)(?:\s|$)"
    r"|(?:^|[\s;&|(])(?:[A-Za-z0-9_./@+-]+/)?(?:pip|pip3|npm|pnpm|yarn)\s+(?:install|add|publish)(?:\s|$)",
    re.IGNORECASE,
)
_URL_HOST_RE = re.compile(r"""(?:https?|ftp)://([^/:\s?#'";|&]+)""", re.IGNORECASE)


class PolicyConfigurationError(ValueError):
    pass


def enforceable_egress_domains(allow_domains: object) -> list[str]:
    if not isinstance(allow_domains, list):
        return []
    domains: list[str] = []
    for pattern in allow_domains:
        if not isinstance(pattern, str):
            continue
        entry = pattern.strip().lower().rstrip(".")
        if not entry:
            continue
        if entry.startswith("*."):
            entry = entry[1:]
        if any(character in entry for character in "*?[]"):
            continue
        if entry not in domains:
            domains.append(entry)
    suffixes = [item for item in domains if item.startswith(".")]
    return [item for item in domains if not any(item != other and domain_allowed(item, [other]) for other in suffixes)]


def intersect_domains(lists: list[list[str]]) -> list[str]:
    if not lists:
        return []
    candidates = sorted({item for entries in lists for item in entries})
    shared = [
        item
        for item in candidates
        if all(
            any(
                (not item.startswith(".") or entry.startswith(".")) and domain_allowed(item, [entry])
                for entry in entries
            )
            for entries in lists
        )
    ]
    return enforceable_egress_domains(shared)


def destination_allowed(host: str, rules: dict) -> bool:
    if domain_allowed(host, enforceable_egress_domains(rules.get("deny_domains"))):
        return False
    return not rules.get("deny_all") or domain_allowed(host, enforceable_egress_domains(rules.get("allow_domains")))


def llm_egress_hosts(base_urls: list) -> list[str]:
    from urllib.parse import urlparse

    hosts: list[str] = []
    for base_url in base_urls:
        if not isinstance(base_url, str) or not base_url.strip():
            continue
        try:
            host = (urlparse(base_url.strip()).hostname or "").strip().lower()
        except ValueError:
            continue
        if host and host not in hosts:
            hosts.append(host)
    return hosts


_HOST_ARGUMENT_RE = re.compile(
    r"""(?:^|\s)['"]?(?:[A-Za-z0-9._-]+@)?([A-Za-z0-9.-]+\.[A-Za-z]{2,})(?::\d+)?(?=[/\s'";|&]|$)"""
)


def network_command_hosts(command: str) -> set[str] | None:
    if not _NETWORK_COMMAND_RE.search(command):
        return None
    hosts = {match.lower().rstrip(".") for match in _URL_HOST_RE.findall(command)}
    hosts.update(match.lower().rstrip(".") for match in _HOST_ARGUMENT_RE.findall(command))
    return hosts


@dataclass(frozen=True, slots=True)
class PermissionDecision:
    allowed: bool
    reason: str | None = None
    requires_approval: bool = False
    policy_name: str | None = None


class PermissionEnforcer:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession] | None) -> None:
        self.session_factory = session_factory

    async def get_policy(self, agent: Agent) -> PermissionPolicy | None:
        """Primary policy plus chained extras, merged (deny-wins, allow-union)."""
        policies = await self.get_policies(agent)
        return self._merge_policies(policies)

    async def get_policies(self, agent: Agent) -> list[PermissionPolicy]:
        """All policies assigned to the agent: primary first, then chained extras."""
        try:
            ids = policy_ids(
                getattr(agent, "permission_policy_id", None), getattr(agent, "permission_policy_ids", None)
            )
        except ValueError as exc:
            raise PolicyConfigurationError("Invalid agent policy references") from exc
        if not ids:
            return []
        if self.session_factory is None:
            raise PolicyConfigurationError("Permission service unavailable")
        async with self.session_factory() as session:
            loaded: list[PermissionPolicy] = []
            for pid in ids:
                policy = await session.get(PermissionPolicy, pid)
                if policy is None:
                    raise PolicyConfigurationError("An assigned permission policy is missing")
                if self._validate_policy(policy):
                    raise PolicyConfigurationError(f"Invalid permission policy: {policy.name}")
                loaded.append(policy)
            return loaded

    def _merge_policies(self, policies: list[PermissionPolicy]) -> PermissionPolicy | None:
        if not policies:
            return None
        if len(policies) == 1:
            return policies[0]

        def union(*lists: list) -> list:
            seen: set[str] = set()
            out: list[str] = []
            for lst in lists:
                for item in lst:
                    if isinstance(item, str) and item not in seen:
                        seen.add(item)
                        out.append(item)
            return out

        tool_allow: list[str] = []
        tool_deny: list[str] = []
        path_allow: list[str] = []
        path_deny: list[str] = []
        cmd_allow: list[str] = []
        cmd_deny: list[str] = []
        approval: list[str] = []
        explicit_network = False
        deny_delegation = False
        domain_lists: list[list[str]] = []
        deny_domains: list[str] = []
        names: list[str] = []

        for p in policies:
            names.append(p.name)
            tr = p.tool_rules or {}
            deny_delegation |= tr.get("deny_delegation") is True
            tool_allow = union(tool_allow, self._patterns(tr.get("allow")))
            tool_deny = union(tool_deny, self._patterns(tr.get("deny")))
            pr = p.path_rules or {}
            path_allow = union(path_allow, self._patterns(pr.get("allow_paths")))
            path_deny = union(path_deny, self._patterns(pr.get("deny_paths")))
            cr = p.command_rules or {}
            cmd_allow = union(cmd_allow, self._patterns(cr.get("allow")))
            cmd_deny = union(cmd_deny, self._patterns(cr.get("deny")))
            ar = p.approval_rules or {}
            approval = union(approval, self._patterns(ar.get("require_approval_for")))
            nr = p.network_rules or {}
            if "deny_all" not in nr:
                continue
            explicit_network = True
            deny_domains = union(deny_domains, enforceable_egress_domains(nr.get("deny_domains")))
            if nr.get("deny_all"):
                domain_lists.append(enforceable_egress_domains(nr.get("allow_domains")))

        network = (
            {
                "allow_domains": intersect_domains(domain_lists),
                "deny_all": bool(domain_lists),
                "deny_domains": enforceable_egress_domains(deny_domains),
            }
            if explicit_network
            else {"inherit": True}
        )

        return PermissionPolicy(
            id="chained",
            name=" + ".join(names),
            description=f"Chained policies: {', '.join(names)}",
            tool_rules={"allow": tool_allow, "deny": tool_deny, "deny_delegation": deny_delegation},
            path_rules={"allow_paths": path_allow, "deny_paths": path_deny},
            command_rules={"allow": cmd_allow, "deny": cmd_deny},
            network_rules=network,
            approval_rules={
                "require_approval_for": approval,
                "auto_approve_threshold": min(
                    ((p.approval_rules or {}).get("auto_approve_threshold", "medium") for p in policies),
                    key=lambda level: {"low": 0, "medium": 1, "high": 2}.get(level, -1),
                )
                if policies
                else "medium",
            },
            is_system=all(p.is_system for p in policies),
        )

    async def evaluate(
        self,
        agent: Agent,
        tool_name: str,
        tool_input: dict,
        master_agent: Agent | None = None,
    ) -> PermissionDecision:
        try:
            policy = await self.get_policy(agent)
        except PolicyConfigurationError as exc:
            return PermissionDecision(False, str(exc))
        decision = self.evaluate_policy(agent, policy, tool_name, tool_input)
        if not decision.allowed:
            return decision
        if master_agent is not None and master_agent.id != agent.id:
            try:
                master_policy = await self.get_policy(master_agent)
            except PolicyConfigurationError as exc:
                return PermissionDecision(False, str(exc))
            if master_policy is not None:
                master_decision = self.evaluate_policy(master_agent, master_policy, tool_name, tool_input)
                if not master_decision.allowed:
                    return PermissionDecision(
                        False,
                        f"{master_decision.reason} (inherited from master agent '{master_agent.name}')",
                        policy_name=master_decision.policy_name,
                    )
                if master_decision.requires_approval:
                    return master_decision
        return decision

    def evaluate_policy(
        self,
        agent: Agent,
        policy: PermissionPolicy | None,
        tool_name: str,
        tool_input: dict,
    ) -> PermissionDecision:
        tool_name = tool_name.strip().lower()
        if not tool_name:
            return PermissionDecision(False, "Tool name is required")
        if policy is None:
            return PermissionDecision(True)
        policy_error = self._validate_policy(policy)
        if policy_error:
            return PermissionDecision(
                False,
                f"Invalid permission policy '{policy.name}': {policy_error}",
                policy_name=policy.name,
            )

        if _is_delegation_tool(tool_name) and (policy.tool_rules or {}).get("deny_delegation"):
            return PermissionDecision(
                False, f"Delegation is disabled by policy '{policy.name}'", policy_name=policy.name
            )
        value = self._tool_value(agent, tool_name, tool_input)
        tool_subjects = [tool_name]
        if value:
            tool_subjects.append(f"{tool_name}:{value}")

        allowed, reason = self._check_allow_deny(
            tool_subjects,
            (policy.tool_rules or {}).get("allow", []),
            (policy.tool_rules or {}).get("deny", []),
            f"Tool '{tool_name}'",
            policy.name,
        )
        if not allowed:
            return PermissionDecision(False, reason, policy_name=policy.name)

        if tool_name in _SHELL_TOOLS:
            command = str(tool_input.get("command") or "").strip()
            allowed, reason = self._check_allow_deny(
                [command],
                (policy.command_rules or {}).get("allow", []),
                (policy.command_rules or {}).get("deny", []),
                "Command",
                policy.name,
            )
            if not allowed:
                return PermissionDecision(False, reason, policy_name=policy.name)
            allowed, reason = self._check_network_rules(policy, command)
            if not allowed:
                return PermissionDecision(False, reason, policy_name=policy.name)

        if tool_name in _FILE_TOOLS:
            path = self._normalize_path(agent, self._path_input(tool_input))
            allowed, reason = self._check_allow_deny(
                [path],
                (policy.path_rules or {}).get("allow_paths", []),
                (policy.path_rules or {}).get("deny_paths", []),
                f"Path '{path}'",
                policy.name,
            )
            if not allowed:
                return PermissionDecision(False, reason, policy_name=policy.name)

        requires_approval = self._requires_approval(policy, tool_name, value)
        return PermissionDecision(True, requires_approval=requires_approval, policy_name=policy.name)

    @staticmethod
    def apply_runtime_approval(decision: PermissionDecision, approval_mode: str | None) -> PermissionDecision:
        if not decision.allowed or not decision.requires_approval:
            return decision
        return replace(
            decision,
            allowed=False,
            reason="Manual approval is required by policy; this operation has no approval channel",
        )

    def _check_allow_deny(
        self,
        subjects: list[str],
        allow: object,
        deny: object,
        label: str,
        policy_name: str,
    ) -> tuple[bool, str | None]:
        deny_patterns = self._patterns(deny)
        if any(self._matches(subject, pattern) for pattern in deny_patterns for subject in subjects):
            return False, f"{label} denied by policy '{policy_name}'"
        allow_patterns = self._patterns(allow)
        if allow_patterns and not any(
            self._matches(subject, pattern) for pattern in allow_patterns for subject in subjects
        ):
            return False, f"{label} not in allowlist of policy '{policy_name}'"
        return True, None

    def _check_network_rules(self, policy: PermissionPolicy, command: str) -> tuple[bool, str | None]:
        rules = policy.network_rules or {}
        hosts = network_command_hosts(command)
        if hosts is None:
            return True, None
        if (hosts or not rules.get("deny_all")) and all(destination_allowed(host, rules) for host in hosts):
            return True, None
        return False, f"Network access denied by policy '{policy.name}'"

    def _requires_approval(self, policy: PermissionPolicy, tool_name: str, value: str) -> bool:
        patterns = self._patterns((policy.approval_rules or {}).get("require_approval_for", []))
        subjects = [tool_name, f"{tool_name}:{value}"]
        if value:
            subjects.append(value)
        return any(self._matches(subject, pattern) for pattern in patterns for subject in subjects)

    def _tool_value(self, agent: Agent, tool_name: str, tool_input: dict) -> str:
        if tool_name in _SHELL_TOOLS:
            return str(tool_input.get("command") or "").strip()
        if tool_name in _FILE_TOOLS:
            return self._normalize_path(agent, self._path_input(tool_input))
        action = tool_input.get("action")
        return str(action).strip() if action is not None else ""

    @staticmethod
    def _path_input(tool_input: dict) -> str:
        return str(tool_input.get("path") or tool_input.get("file_path") or ".")

    @staticmethod
    def _normalize_path(agent: Agent, value: str) -> str:
        value = value.replace("\\", "/").strip()
        workspace = f"/app/workspaces/agent-{agent.id}"
        if value == workspace or value.startswith(f"{workspace}/"):
            value = f"/workspace{value[len(workspace) :]}"
        elif not value.startswith("/"):
            value = f"/workspace/{value}"
        return posixpath.normpath(value)

    @staticmethod
    def _patterns(value: object) -> list[str]:
        if not isinstance(value, list):
            return []
        return [str(pattern) for pattern in value if isinstance(pattern, str) and pattern]

    @staticmethod
    def _validate_policy(policy: PermissionPolicy) -> str | None:
        list_fields = {
            "tool_rules": ("allow", "deny"),
            "path_rules": ("allow_paths", "deny_paths"),
            "command_rules": ("allow", "deny"),
            "network_rules": ("allow_domains", "deny_domains"),
            "approval_rules": ("require_approval_for",),
        }
        for attribute, fields in list_fields.items():
            rules = getattr(policy, attribute, None)
            if rules is None:
                continue
            if not isinstance(rules, dict):
                return f"{attribute} must be an object"
            for field in fields:
                value = rules.get(field)
                if value is not None and (
                    not isinstance(value, list) or any(not isinstance(item, str) for item in value)
                ):
                    return f"{attribute}.{field} must be a list of strings"
        network_rules = policy.network_rules or {}
        from hermeshq.schemas.permission_policy import validate_network

        try:
            validate_network(dict(network_rules))
        except ValueError as exc:
            return str(exc)
        if "deny_all" not in network_rules and (
            network_rules.get("deny_domains") or network_rules.get("allow_domains")
        ):
            return "Missing network mode"
        tool_rules = policy.tool_rules or {}
        if "deny_delegation" in tool_rules and not isinstance(tool_rules["deny_delegation"], bool):
            return "tool_rules.deny_delegation must be a boolean"
        return None

    @staticmethod
    def _matches(text: str, pattern: str) -> bool:
        if pattern == "*":
            return True
        if pattern.endswith("/**") and text == pattern[:-3]:
            return True
        return fnmatch.fnmatchcase(text, pattern)
