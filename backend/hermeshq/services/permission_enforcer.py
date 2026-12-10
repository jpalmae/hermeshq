from __future__ import annotations

import fnmatch
import posixpath
import re
from dataclasses import dataclass, replace

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from hermeshq.models.agent import Agent
from hermeshq.models.permission_policy import PermissionPolicy

_FILE_TOOLS = {"read", "write", "edit", "file", "grep", "find", "ls"}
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
_URL_HOST_RE = re.compile(r"(?:https?|ftp)://([^/:\s]+)", re.IGNORECASE)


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
    return domains


def llm_egress_hosts(base_urls: list) -> list[str]:
    """Squid-allowlist entries for the hosts an agent needs to reach its own model.

    A deny_all policy must never sever the agent's LLM endpoint or it cannot
    operate at all, so callers always union these into the per-execution
    allowlist."""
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


_HOST_ARGUMENT_RE = re.compile(r"(?:^|\s)(?:[A-Za-z0-9._-]+@)?([A-Za-z0-9.-]+\.[A-Za-z]{2,})(?::\d+)?(?:[/\s]|$)")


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
        ids: list[str] = []
        if agent.permission_policy_id:
            ids.append(agent.permission_policy_id)
        for pid in getattr(agent, "permission_policy_ids", None) or []:
            if isinstance(pid, str) and pid and pid not in ids:
                ids.append(pid)
        if not ids or self.session_factory is None:
            return []
        async with self.session_factory() as session:
            loaded: list[PermissionPolicy] = []
            for pid in ids:
                policy = await session.get(PermissionPolicy, pid)
                if policy is not None:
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
        deny_all = False
        domain_lists: list[list[str]] = []
        deny_domains: list[str] = []
        names: list[str] = []

        for p in policies:
            names.append(p.name)
            tr = p.tool_rules or {}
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
            deny_domains = union(deny_domains, self._patterns(nr.get("deny_domains")))
            if nr.get("deny_all"):
                deny_all = True
                domain_lists.append(self._patterns(nr.get("allow_domains")))

        if domain_lists:
            allow_domains: list[str] = []
            for domain in domain_lists[0]:
                if all(domain in lst for lst in domain_lists[1:]):
                    allow_domains.append(domain)
        else:
            allow_domains = []

        return PermissionPolicy(
            id="chained",
            name=" + ".join(names),
            description=f"Chained policies: {', '.join(names)}",
            tool_rules={"allow": tool_allow, "deny": tool_deny},
            path_rules={"allow_paths": path_allow, "deny_paths": path_deny},
            command_rules={"allow": cmd_allow, "deny": cmd_deny},
            network_rules={"allow_domains": allow_domains, "deny_all": deny_all, "deny_domains": deny_domains},
            approval_rules={
                "require_approval_for": approval,
                "auto_approve_threshold": min(
                    (p.approval_rules or {}).get("auto_approve_threshold", "medium") for p in policies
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
        if _is_delegation_tool(tool_name):
            policy = await self.get_policy(agent)
            rules = (policy.tool_rules or {}) if policy is not None else {}
            if isinstance(rules, dict) and rules.get("deny_delegation") is True:
                return PermissionDecision(
                    False,
                    f"Delegation is disabled by policy '{policy.name}'",
                    policy_name=policy.name,
                )
            return PermissionDecision(True)
        policy = await self.get_policy(agent)
        decision = self.evaluate_policy(agent, policy, tool_name, tool_input)
        if not decision.allowed:
            return decision
        if master_agent is not None and master_agent.id != agent.id:
            master_policy = await self.get_policy(master_agent)
            if master_policy is not None:
                master_decision = self.evaluate_policy(master_agent, master_policy, tool_name, tool_input)
                if not master_decision.allowed:
                    return PermissionDecision(
                        False,
                        f"{master_decision.reason} (inherited from master agent '{master_agent.name}')",
                        policy_name=master_decision.policy_name,
                    )
        return decision

    def evaluate_policy(
        self,
        agent: Agent,
        policy: PermissionPolicy | None,
        tool_name: str,
        tool_input: dict,
    ) -> PermissionDecision:
        tool_name = tool_name.strip()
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
        mode = (approval_mode or "inherit").strip().lower().replace("_", "-")
        if mode in {"inherit", "off", "on-failure"}:
            return replace(decision, requires_approval=False)
        if mode == "on-request":
            return replace(
                decision,
                allowed=False,
                reason="Manual approval is required but no human approval channel is available",
            )
        return replace(
            decision,
            allowed=False,
            reason=f"Unsupported approval mode '{approval_mode}'",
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
        if not rules.get("deny_all") or not _NETWORK_COMMAND_RE.search(command):
            return True, None
        allowed_domains = self._patterns(rules.get("allow_domains", []))
        hosts = {match.lower().rstrip(".") for match in _URL_HOST_RE.findall(command)}
        if not hosts:
            hosts.update(match.lower().rstrip(".") for match in _HOST_ARGUMENT_RE.findall(command))
        if (
            hosts
            and allowed_domains
            and all(any(self._matches(host, pattern.lower()) for pattern in allowed_domains) for host in hosts)
        ):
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
            "network_rules": ("allow_domains",),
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
        if "deny_all" in network_rules and not isinstance(network_rules["deny_all"], bool):
            return "network_rules.deny_all must be a boolean"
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
