import hashlib
import json
from datetime import UTC, datetime
from typing import NamedTuple
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.core.security import is_admin
from hermeshq.models.activity import ActivityLog
from hermeshq.models.agent import Agent
from hermeshq.models.messaging_channel import MessagingChannel
from hermeshq.models.node import Node
from hermeshq.models.provider import ProviderDefinition
from hermeshq.models.public_chat import PublicChatApiKey
from hermeshq.models.secret import Secret
from hermeshq.models.task import Task
from hermeshq.models.user import User
from hermeshq.models.user_m365_token import UserM365Token
from hermeshq.schemas.diagnostics import AgentDiagnostics, DiagnosticCheck
from hermeshq.services.egress_policy import effective_settings, network_revision
from hermeshq.services.managed_capabilities import list_managed_integrations
from hermeshq.services.managed_integration_config import build_trusted_integration_config
from hermeshq.services.provider_catalog import normalize_runtime_provider
from hermeshq.services.schedule_notifications import BRIDGE_LIVENESS_WINDOW
from hermeshq.services.task_visibility import execution_clause, task_visibility_clause

MODEL_PROMPT = "Respond only with MODEL_OK. Do not use tools."
DELEGATED = {"ms365-mail", "ms365-calendar", "ms365-teams", "sharepoint"}


class ModelSettings(NamedTuple):
    provider: str
    model: str
    host: str
    credential: str
    revision: str


def _revision(*values) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()


async def _secret_versions(db: AsyncSession, names: set[str]) -> dict:
    if not names:
        return {}
    rows = await db.execute(select(Secret.name, Secret.updated_at).where(Secret.name.in_(names)))
    return dict(rows.all())


async def model_settings(db: AsyncSession, agent: Agent) -> ModelSettings:
    runtime = normalize_runtime_provider(agent.provider)
    candidates = list(
        (await db.scalars(select(ProviderDefinition).where(ProviderDefinition.runtime_provider == runtime))).all()
    )
    url = (agent.base_url or "").strip().rstrip("/")
    provider = next((p for p in candidates if p.slug == agent.provider), None)
    if not provider:
        matches = [p for p in candidates if (p.base_url or "").rstrip("/") == url]
        if len(matches) == 1:
            provider = matches[0]
        elif len(candidates) == 1:
            provider = candidates[0]
    model = agent.model
    if agent.runtime_type != "pi" and agent.use_provider_default and provider and provider.default_model:
        model = provider.default_model
    refs = {ref for ref in (agent.api_key_ref, agent.fallback_api_key_ref) if ref}
    versions = await _secret_versions(db, refs)
    credential = (
        "sdk"
        if runtime == "bedrock" and not agent.api_key_ref
        else ("key_present" if agent.api_key_ref in versions else "key_missing")
    )
    name = provider.name if provider else agent.provider
    try:
        host = urlsplit(url or (provider.base_url if provider else "") or "").hostname
    except ValueError:
        host = None
    revision = _revision(
        agent.runtime_type,
        agent.runtime_profile,
        agent.provider,
        agent.base_url,
        agent.model,
        model,
        agent.use_provider_default,
        agent.api_key_ref,
        versions,
        agent.fallback_provider,
        agent.fallback_model,
        agent.fallback_api_key_ref,
        agent.fallback_base_url,
        agent.pi_config,
        agent.system_prompt,
        agent.permission_policy_id,
        agent.permission_policy_ids,
        await network_revision(db, agent),
        provider.updated_at if provider else None,
    )
    return ModelSettings(name, model, host or "", credential, revision)


def _integration_data(agent: Agent, package: dict) -> tuple[dict, set[str]]:
    cfg = build_trusted_integration_config(agent, package["slug"], package) or {}
    names = {f["name"] for f in package.get("fields", []) if f.get("kind") == "secret_ref"}
    refs = {v for k, v in cfg.items() if v and (k in names or k.endswith("_ref"))}
    return cfg, refs


def _integration_revision(package: dict, cfg: dict, refs: set[str], versions: dict) -> str:
    return _revision(package.get("version"), cfg, {r: versions.get(r) for r in refs})


async def record_check(db: AsyncSession, agent: Agent, package: dict, scope: str, outcome: str) -> None:
    cfg, refs = _integration_data(agent, package)
    version = _integration_revision(package, cfg, refs, await _secret_versions(db, refs))
    db.add(
        ActivityLog(
            agent_id=agent.id,
            event_type="diagnostic.integration",
            severity="warning" if outcome == "problem" else "info",
            message=f"{package['slug']} · {scope} · {outcome}",
            details={"slug": package["slug"], "scope": scope, "outcome": outcome, "revision": version},
        )
    )
    await db.commit()


async def _integrations(db: AsyncSession, agent: Agent, user: User, enabled: list[str]) -> list[DiagnosticCheck]:
    configs = agent.integration_configs or {}
    if not isinstance(configs, dict) or not configs:
        return []
    packages = {p["slug"]: p for p in list_managed_integrations(enabled) if p["slug"] in configs}
    data = {slug: _integration_data(agent, p) for slug, p in packages.items()}
    versions = await _secret_versions(db, {r for _, refs in data.values() for r in refs})
    slug_field = ActivityLog.details["slug"].as_string()
    logs = await db.scalars(
        select(ActivityLog)
        .where(ActivityLog.agent_id == agent.id, ActivityLog.event_type == "diagnostic.integration")
        .distinct(slug_field)
        .order_by(slug_field, ActivityLog.created_at.desc(), ActivityLog.id.desc())
    )
    last = {log.details.get("slug"): log for log in logs}
    checks = []
    if DELEGATED.intersection(configs):
        account = (
            await db.execute(
                select(UserM365Token.revoked_at, UserM365Token.expires_at).where(UserM365Token.user_id == user.id)
            )
        ).first()
        linked = bool(account and account.revoked_at is None)
        expired = linked and account.expires_at and account.expires_at <= datetime.now(UTC)
        checks.append(
            DiagnosticCheck(
                area="account",
                value="Microsoft 365",
                target="account",
                status="problem" if not linked else "unknown" if expired else "configured",
                reason="unlinked" if not linked else "recheck" if expired else "linked",
            )
        )
    for slug in sorted(configs):
        package = packages.get(slug)
        check = DiagnosticCheck(
            area="integration",
            value=package["name"] if package else slug,
            target="integrations",
            status="unknown",
            reason="untested",
        )
        if package is None:
            check.status, check.reason = "problem", "unavailable"
        else:
            cfg, refs = data[slug]
            log = last.get(slug)
            if log:
                check.scope, check.checked_at = log.details.get("scope"), log.created_at
                if log.details.get("revision") != _integration_revision(package, cfg, refs, versions):
                    check.status, check.reason = "stale", "changed"
                else:
                    check.status = log.details["outcome"]
                    check.reason = {"problem": "check_failed", "ok": "scope_ok"}.get(check.status, "untested")
            if any(not cfg.get(k, "").strip() for k in package.get("required_fields", [])) or refs - versions.keys():
                check.status, check.reason = "problem", "incomplete"
        checks.append(check)
    return checks


async def diagnostics(db: AsyncSession, agent: Agent, user: User, state, enabled: list[str]) -> AgentDiagnostics:
    now = datetime.now(UTC)
    node = await db.get(Node, agent.node_id)
    runtime = state.supervisor.runtimes.get(agent.runtime_type)
    settings = await model_settings(db, agent)
    checks = []

    def add(area, value, ok, reason, target):
        checks.append(
            DiagnosticCheck(area=area, value=value, status="ok" if ok else "problem", reason=reason, target=target)
        )

    add(
        "agent",
        agent.name,
        not agent.is_archived and agent.status == "running",
        "archived" if agent.is_archived else agent.status,
        "conversation",
    )
    online = node and node.status == "online"
    add("node", node.name if node else None, online, "online" if online else "offline", "nodes")
    available = runtime and runtime.available
    add(
        "runtime",
        f"{agent.runtime_type} · {agent.runtime_profile}",
        available,
        "available" if available else "unavailable",
        "config",
    )
    checks.append(
        DiagnosticCheck(
            area="credential",
            value=settings.provider,
            target="config",
            status="problem" if settings.credential == "key_missing" else "configured",
            reason=settings.credential,
        )
    )
    model = DiagnosticCheck(
        area="model",
        value=" · ".join(filter(None, [settings.provider, settings.model, settings.host if is_admin(user) else None])),
        status="unknown",
        reason="untested",
        target="config",
    )
    scope = [Task.agent_id == agent.id, execution_clause()]
    if not is_admin(user):
        scope.append(task_visibility_clause(user.id))
    probe = (
        await db.execute(
            select(Task.id, Task.queued_at, Task.completed_at, Task.status, Task.response, Task.metadata_json)
            .where(*scope, Task.metadata_json["model_check"].as_string().isnot(None))
            .order_by(Task.queued_at.desc(), Task.id.desc())
            .limit(1)
        )
    ).first()
    if probe:
        model.task_id, model.checked_at = probe.id, probe.completed_at or probe.queued_at
        if probe.metadata_json["model_check"] != settings.revision:
            model.status, model.reason = "stale", "changed"
        elif probe.status in ("pending", "queued", "running"):
            model.status, model.reason = "pending", probe.status
        elif (
            probe.status == "completed"
            and not probe.metadata_json.get("resultado_incompleto")
            and (probe.response or "").strip() == "MODEL_OK"
        ):
            model.status, model.reason = "ok", "responded_fallback" if agent.fallback_provider else "responded"
        else:
            model.status, model.reason = "problem", "check_failed"
    checks.append(model)
    recent = (
        await db.execute(
            select(Task.id, Task.status, Task.completed_at, Task.metadata_json["resultado_incompleto"].as_boolean())
            .where(*scope, Task.completed_at.isnot(None), Task.metadata_json["model_check"].as_string().is_(None))
            .order_by(Task.completed_at.desc(), Task.id.desc())
            .limit(1)
        )
    ).first()
    if recent:
        task_id, status, finished, partial = recent
        result = "partial" if status == "completed" and partial else status
        checks.append(
            DiagnosticCheck(
                area="last_run",
                status="ok" if result == "completed" else "unknown" if result == "cancelled" else "problem",
                reason=result,
                checked_at=finished,
                task_id=task_id,
            )
        )
    effective = await effective_settings(db, state.permission_enforcer, agent)
    network = effective["network"]
    checks.append(
        DiagnosticCheck(
            area="network",
            value=effective.get("policy_error") or network["source"],
            status="problem" if effective.get("policy_error") or effective.get("blocked_model_hosts") else "configured",
            reason=network["mode"],
            target="permissions",
        )
    )
    tools = await db.scalars(
        select(Task.tool_calls)
        .where(*scope, Task.completed_at.isnot(None))
        .order_by(Task.completed_at.desc())
        .limit(20)
    )
    observed = {
        name[:100]
        for calls in tools
        for call in (calls or [])
        if isinstance(call, dict) and isinstance(name := call.get("name") or call.get("tool"), str) and name
    }
    checks.extend(await _integrations(db, agent, user, enabled))
    channels = await db.scalars(
        select(MessagingChannel)
        .where(MessagingChannel.agent_id == agent.id, MessagingChannel.enabled.is_(True))
        .order_by(MessagingChannel.platform)
    )
    for channel in channels:
        ok = channel.status == "running" and not channel.last_error
        add("channel", channel.platform, ok, "running" if ok else "channel_down", "channels")
    keys = select(PublicChatApiKey.label, PublicChatApiKey.last_notification_poll_at).where(
        PublicChatApiKey.agent_id == agent.id, PublicChatApiKey.is_active.is_(True)
    )
    if is_admin(user):
        keys = keys.where(PublicChatApiKey.bound_user_id.isnot(None) | PublicChatApiKey.trust_sender_id.is_(True))
    else:
        keys = keys.where(PublicChatApiKey.bound_user_id == user.id)
    for label, polled in await db.execute(keys.order_by(PublicChatApiKey.label)):
        live = polled and now - polled <= BRIDGE_LIVENESS_WINDOW
        checks.append(
            DiagnosticCheck(
                area="bridge",
                value=label,
                target="deliveries",
                checked_at=polled,
                status="ok" if live else "stale" if polled else "unknown",
                reason="poll_recent" if live else "poll_stale" if polled else "poll_missing",
            )
        )
    return AgentDiagnostics(
        checked_at=now,
        checks=checks,
        toolsets=effective["toolsets"] or [],
        excluded=effective["disabled_toolsets"] or [],
        full_access=effective["full_access"],
        observed=sorted(observed),
    )
