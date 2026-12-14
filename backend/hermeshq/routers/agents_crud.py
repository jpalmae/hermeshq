"""Agent CRUD endpoints – create, list, get, update, delete (archive)."""

from __future__ import annotations

import contextlib
import logging
from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import delete, false, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from hermeshq.core.events import EventAudience
from hermeshq.core.security import (
    ensure_agent_access,
    get_accessible_agent_ids,
    get_current_user,
    is_admin,
    require_admin,
)
from hermeshq.database import get_db_session
from hermeshq.models.activity import ActivityLog
from hermeshq.models.agent import Agent
from hermeshq.models.messaging_channel import MessagingChannel
from hermeshq.models.scheduled_task import ScheduledTask
from hermeshq.models.task import Task
from hermeshq.models.user import User
from hermeshq.routers.agents_shared import (
    USER_EDITABLE_FIELDS,
    _active_agent_clause,
    _apply_agent_runtime_behavior_settings,
    _apply_runtime_profile_defaults,
    _load_enabled_integration_slugs,
    _normalize_integration_configs,
    _resolve_runtime_defaults,
    _serialize_agent,
    _sync_agent_integration_toolsets,
    _validate_hermes_version,
    _validate_supervisor,
)
from hermeshq.schemas.agent import AgentCreate, AgentRead, AgentUpdate
from hermeshq.services.agent_identity import derive_agent_identity, ensure_unique_agent_slug, slugify_agent_value
from hermeshq.services.audit import extract_ip, record_audit, redact_sensitive
from hermeshq.services.auxiliary_models import encrypt_auxiliary_models
from hermeshq.services.policy_store import validate_assignments
from hermeshq.services.runtime_profiles import normalize_runtime_profile_slug

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agents", tags=["agents"])


# ------------------------------------------------------------------
# LIST
# ------------------------------------------------------------------


@router.get("", response_model=list[AgentRead])
async def list_agents(
    request: Request,
    include_archived: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> list[AgentRead]:
    statement = select(Agent).options(selectinload(Agent.node)).order_by(Agent.created_at.asc())
    if not include_archived:
        statement = statement.where(_active_agent_clause())
    if not is_admin(current_user):
        accessible_ids = await get_accessible_agent_ids(db, current_user)
        statement = statement.where(Agent.id.in_(accessible_ids)) if accessible_ids else statement.where(false())
    result = await db.execute(statement)
    agents: list[AgentRead] = []
    for agent in result.scalars().all():
        try:
            agents.append(_serialize_agent(request, agent))
        except Exception:
            logger.exception("Failed to serialize agent %s; skipping", agent.id)
    return agents


# ------------------------------------------------------------------
# CREATE
# ------------------------------------------------------------------


@router.post("", response_model=AgentRead, status_code=status.HTTP_201_CREATED)
async def create_agent(
    payload: AgentCreate,
    request: Request,
    admin_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> AgentRead:
    from hermeshq.models.node import Node

    await validate_assignments(db, payload.model_dump())
    node = await db.get(Node, payload.node_id)
    if not node:
        raise HTTPException(status_code=404, detail="Node not found")
    await _validate_supervisor(db, None, payload.supervisor_agent_id)
    runtime_defaults = await _resolve_runtime_defaults(db, payload)
    friendly_name, name, slug = derive_agent_identity(
        friendly_name=payload.friendly_name,
        name=payload.name,
        slug=payload.slug,
    )
    unique_slug = await ensure_unique_agent_slug(db, slug)
    hermes_version = await _validate_hermes_version(
        request, payload.hermes_version or runtime_defaults.get("hermes_version")
    )
    agent = Agent(
        node_id=payload.node_id,
        name=name,
        friendly_name=friendly_name,
        slug=unique_slug,
        description=payload.description,
        run_mode=payload.run_mode,
        runtime_profile=normalize_runtime_profile_slug(payload.runtime_profile),
        hermes_version=hermes_version,
        approval_mode=None,
        tool_progress_mode=None,
        gateway_notifications_mode=None,
        model=runtime_defaults["model"],
        use_provider_default=payload.use_provider_default,
        provider=runtime_defaults["provider"],
        api_key_ref=runtime_defaults["api_key_ref"],
        base_url=runtime_defaults["base_url"],
        system_prompt=payload.system_prompt,
        soul_md=payload.soul_md,
        enabled_toolsets=list(payload.enabled_toolsets or []),
        disabled_toolsets=list(payload.disabled_toolsets or []),
        skills=payload.skills,
        integration_configs=_normalize_integration_configs(payload.integration_configs),
        team_tags=payload.team_tags,
        supervisor_agent_id=payload.supervisor_agent_id,
        runtime_type=payload.runtime_type,
        pi_config=payload.pi_config,
        permission_policy_id=payload.permission_policy_id,
        permission_policy_ids=list(payload.permission_policy_ids or []),
        desktop_access_enabled=payload.desktop_access_enabled,
        workspace_path="pending",
        auxiliary_models=encrypt_auxiliary_models(
            payload.auxiliary_models,
            request.app.state.secret_vault,
        ),
    )
    _apply_runtime_profile_defaults(
        agent,
        payload.runtime_profile,
        overwrite_toolsets=not payload.enabled_toolsets and not payload.disabled_toolsets,
    )
    if payload.enabled_toolsets is not None:
        agent.enabled_toolsets = list(payload.enabled_toolsets)
    if payload.disabled_toolsets is not None:
        agent.disabled_toolsets = list(payload.disabled_toolsets)
    if payload.integration_configs is not None:
        agent.integration_configs = _normalize_integration_configs(payload.integration_configs)
    _apply_agent_runtime_behavior_settings(
        agent,
        {
            "approval_mode": payload.approval_mode,
            "tool_progress_mode": payload.tool_progress_mode,
            "thinking_mode": payload.thinking_mode or "off",
            "gateway_notifications_mode": payload.gateway_notifications_mode,
        },
    )
    _sync_agent_integration_toolsets(agent, await _load_enabled_integration_slugs(db))
    db.add(agent)
    await db.flush()
    workspace_manager = request.app.state.workspace_manager
    agent.workspace_path = workspace_manager.create_workspace(
        agent.id,
        agent.name,
        payload.system_prompt,
        payload.soul_md,
    )
    await record_audit(
        db,
        action="agent.create",
        target_type="agent",
        target_id=agent.id,
        target_name=agent.name,
        actor_id=admin_user.id,
        actor_username=admin_user.username,
        actor_role=admin_user.role,
        ip_address=extract_ip(request),
        new_value={"name": agent.name, "slug": agent.slug, "provider": agent.provider, "model": agent.model},
    )
    await db.commit()
    await db.refresh(agent)
    await request.app.state.installation_manager.sync_agent_installation(agent)
    result = await db.execute(select(Agent).options(selectinload(Agent.node)).where(Agent.id == agent.id))
    created = result.scalar_one_or_none() or agent
    return _serialize_agent(request, created)


# ------------------------------------------------------------------
# GET
# ------------------------------------------------------------------


@router.get("/{agent_id}", response_model=AgentRead)
async def get_agent(
    agent_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> AgentRead:
    await ensure_agent_access(db, current_user, agent_id)
    result = await db.execute(select(Agent).options(selectinload(Agent.node)).where(Agent.id == agent_id))
    agent = result.scalar_one()
    return _serialize_agent(request, agent)


# ------------------------------------------------------------------
# UPDATE
# ------------------------------------------------------------------


def _runtime_profile_changed(agent: Agent, update_data: dict) -> bool:
    if "runtime_profile" not in update_data:
        return False
    return normalize_runtime_profile_slug(update_data["runtime_profile"]) != normalize_runtime_profile_slug(
        agent.runtime_profile
    )


@router.put("/{agent_id}", response_model=AgentRead)
async def update_agent(
    agent_id: str,
    payload: AgentUpdate,
    request: Request,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> AgentRead:
    agent = await ensure_agent_access(db, current_user, agent_id)
    update_data = payload.model_dump(exclude_unset=True)
    if not is_admin(current_user):
        restricted_fields = sorted(set(update_data) - USER_EDITABLE_FIELDS)
        if restricted_fields:
            raise HTTPException(
                status_code=403,
                detail="You don't have permission to modify some of the selected fields.",
            )
    if {"permission_policy_id", "permission_policy_ids"} & update_data.keys():
        if "permission_policy_ids" in update_data and update_data["permission_policy_ids"] is None:
            update_data["permission_policy_ids"] = []
        await validate_assignments(
            db,
            {
                "permission_policy_id": update_data.get("permission_policy_id", agent.permission_policy_id),
                "permission_policy_ids": update_data.get("permission_policy_ids", agent.permission_policy_ids),
            },
        )
    if "supervisor_agent_id" in update_data:
        await _validate_supervisor(db, agent_id, update_data.get("supervisor_agent_id"))
    # Capture old values BEFORE any mutation for audit trail
    old_snapshot = {k: getattr(agent, k, None) for k in update_data} if update_data else None
    runtime_profile_changed = _runtime_profile_changed(agent, update_data)
    hermes_version_changed = "hermes_version" in update_data
    if hermes_version_changed:
        update_data["hermes_version"] = await _validate_hermes_version(request, update_data.get("hermes_version"))
    current_friendly = (agent.friendly_name or "").strip()
    current_name = (agent.name or "").strip()
    current_slug = (agent.slug or "").strip()
    current_derived_slug = slugify_agent_value(current_friendly or current_name)

    requested_friendly = update_data.get("friendly_name", agent.friendly_name)
    requested_name = update_data.get("name", agent.name)
    requested_slug = update_data.get("slug", agent.slug)

    if "friendly_name" in update_data and "name" not in update_data:
        if not current_name or current_name == current_friendly:
            requested_name = requested_friendly
    if "slug" not in update_data and (not current_slug or current_slug == current_derived_slug):
        requested_slug = requested_friendly or requested_name

    resolved_friendly, resolved_name, resolved_slug = derive_agent_identity(
        friendly_name=requested_friendly,
        name=requested_name,
        slug=requested_slug,
    )
    unique_slug = await ensure_unique_agent_slug(db, resolved_slug, exclude_agent_id=agent_id)

    # If user explicitly sets a model without also toggling use_provider_default,
    # assume they want a custom model (use_provider_default=False).
    # If they set use_provider_default=True explicitly, keep agent.model as fallback.
    if "model" in update_data and "use_provider_default" not in update_data:
        agent.use_provider_default = False
    for field, value in update_data.items():
        if field == "integration_configs":
            continue
        if field == "auxiliary_models" and isinstance(value, dict):
            setattr(
                agent,
                field,
                encrypt_auxiliary_models(value, request.app.state.secret_vault, existing=agent.auxiliary_models),
            )
            continue
        setattr(agent, field, value)
    if "integration_configs" in update_data:
        agent.integration_configs = _normalize_integration_configs(update_data.get("integration_configs"))
    _apply_agent_runtime_behavior_settings(agent, update_data)
    if runtime_profile_changed:
        _apply_runtime_profile_defaults(
            agent,
            update_data.get("runtime_profile"),
            overwrite_toolsets="enabled_toolsets" not in update_data and "disabled_toolsets" not in update_data,
        )
    _sync_agent_integration_toolsets(agent, await _load_enabled_integration_slugs(db))
    agent.friendly_name = resolved_friendly
    agent.name = resolved_name
    agent.slug = unique_slug
    restart_gateway_fields = {
        "name",
        "friendly_name",
        "slug",
        "description",
        "system_prompt",
        "soul_md",
        "skills",
        "team_tags",
        "supervisor_agent_id",
        "can_send_tasks",
        "can_receive_tasks",
        "runtime_profile",
        "hermes_version",
        "approval_mode",
        "tool_progress_mode",
        "gateway_notifications_mode",
        "provider",
        "model",
        "api_key_ref",
        "base_url",
        "fallback_provider",
        "fallback_model",
        "fallback_api_key_ref",
        "fallback_base_url",
    }
    should_restart_gateways = bool(set(update_data).intersection(restart_gateway_fields))
    should_reset_session = (
        runtime_profile_changed
        or hermes_version_changed
        or bool({"approval_mode", "tool_progress_mode", "gateway_notifications_mode"}.intersection(update_data))
    )
    if any(field in update_data for field in ("name", "friendly_name", "slug", "system_prompt", "soul_md")):
        request.app.state.workspace_manager.sync_config(
            agent.id,
            agent.name,
            agent.system_prompt,
            agent.soul_md,
        )
    await record_audit(
        db,
        action="agent.update",
        target_type="agent",
        target_id=agent_id,
        target_name=agent.name,
        actor_id=current_user.id,
        actor_username=current_user.username,
        actor_role=current_user.role,
        ip_address=extract_ip(request),
        old_value=redact_sensitive(old_snapshot),
        new_value=redact_sensitive(update_data) if update_data else None,
    )
    # Pre-fetch channels before commit so the background task doesn't need the request session
    channels_to_restart: list[tuple[str, bool]] = []
    if should_restart_gateways:
        channel_result = await db.execute(
            select(MessagingChannel.platform, MessagingChannel.enabled).where(MessagingChannel.agent_id == agent_id)
        )
        channels_to_restart = list(channel_result.all())

    await db.commit()

    installation_manager = request.app.state.installation_manager
    pty_manager = request.app.state.pty_manager
    gateway_supervisor = request.app.state.gateway_supervisor

    async def _post_save_background() -> None:
        from hermeshq.services.hermes_installation import _invalidate_install_cached

        _invalidate_install_cached(agent.id)
        await installation_manager.sync_agent_installation(agent)
        if should_reset_session:
            await pty_manager.destroy_session(agent_id)
        for platform, enabled in channels_to_restart:
            if enabled:
                await gateway_supervisor.restart_channel(agent_id, platform)

    if "supervisor_agent_id" in update_data:
        background_tasks.add_task(
            request.app.state.event_broker.publish,
            {"type": "agent.hierarchy_changed", "agent_id": agent_id},
            audience=EventAudience.for_agent(agent_id),
        )
    background_tasks.add_task(_post_save_background)

    result = await db.execute(select(Agent).options(selectinload(Agent.node)).where(Agent.id == agent_id))
    return _serialize_agent(request, result.scalar_one())


# ------------------------------------------------------------------
# DELETE (archive)
# ------------------------------------------------------------------


@router.post("/{agent_id}/restore", response_model=AgentRead)
async def restore_agent(
    agent_id: str,
    request: Request,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> AgentRead:
    agent = await db.get(Agent, agent_id, with_for_update=True)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    if not agent.is_archived:
        raise HTTPException(status_code=409, detail="Agent is not archived")
    agent.is_archived = False
    agent.archived_at = None
    agent.archive_reason = None
    agent.status = "stopped"
    db.add(ActivityLog(agent_id=agent.id, event_type="agent.restored", message=f"{agent.name} restored"))
    await record_audit(
        db,
        action="agent.restore",
        target_type="agent",
        target_id=agent_id,
        target_name=agent.name,
        actor_id=current_user.id,
        actor_username=current_user.username,
        actor_role=current_user.role,
        ip_address=extract_ip(request),
    )
    await db.commit()
    return await get_agent(agent_id, request, current_user, db)


@router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent(
    agent_id: str,
    request: Request,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    agent = await db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    if agent.is_archived:
        agent_name = agent.name
        db.expunge(agent)
        await db.execute(delete(Agent).where(Agent.id == agent_id))
        await record_audit(
            db,
            action="agent.permanent_delete",
            target_type="agent",
            target_id=agent_id,
            target_name=agent_name,
            actor_id=current_user.id,
            actor_username=current_user.username,
            actor_role=current_user.role,
            ip_address=extract_ip(request),
            details={"deleted_by": current_user.username},
        )
        await db.commit()
        workspace_manager = getattr(request.app.state, "workspace_manager", None)
        if workspace_manager is not None:
            with contextlib.suppress(Exception):
                workspace_manager.delete_workspace(agent_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    active_task_ids = list(
        (
            await db.execute(
                select(Task.id).where(
                    Task.agent_id == agent_id,
                    Task.status.in_(["queued", "running"]),
                )
            )
        ).scalars()
    )

    supervisor = request.app.state.supervisor
    if agent.status == "running":
        with contextlib.suppress(ValueError):
            await supervisor.stop_agent(agent_id)
    for task_id in active_task_ids:
        await supervisor.cancel_task(task_id)
    channel_platforms = list(
        (await db.execute(select(MessagingChannel.platform).where(MessagingChannel.agent_id == agent_id))).scalars()
    )
    for platform in channel_platforms:
        with contextlib.suppress(Exception):
            await request.app.state.gateway_supervisor.stop_channel(agent_id, platform)

    await db.execute(update(Agent).where(Agent.supervisor_agent_id == agent_id).values(supervisor_agent_id=None))
    await db.execute(
        update(Task)
        .where(Task.agent_id == agent_id, Task.status == "queued")
        .values(status="cancelled", error_message="Agent archived", completed_at=func.now())
    )
    await db.execute(
        update(Task)
        .where(Task.agent_id == agent_id, Task.status == "running")
        .values(status="cancelled", error_message="Agent archived", completed_at=func.now())
    )
    await db.execute(
        update(MessagingChannel).where(MessagingChannel.agent_id == agent_id).values(enabled=False, status="stopped")
    )
    await db.execute(update(ScheduledTask).where(ScheduledTask.agent_id == agent_id).values(enabled=False))

    was_already_archived = agent.is_archived
    agent.status = "stopped"
    agent.is_archived = True
    agent.service_token_version = (agent.service_token_version or 1) + 1
    agent.archived_at = datetime.now(UTC)
    agent.archive_reason = f"Archived by {current_user.username}"
    agent.last_activity = agent.archived_at
    db.add(
        ActivityLog(
            agent_id=agent.id,
            event_type="agent.archived",
            severity="info",
            message=f"{agent.name} archived",
            details={"archived_by": current_user.username},
        )
    )
    action_label = "agent.permanent_delete" if was_already_archived else "agent.archive"
    await record_audit(
        db,
        action=action_label,
        target_type="agent",
        target_id=agent.id,
        target_name=agent.name,
        actor_id=current_user.id,
        actor_username=current_user.username,
        actor_role=current_user.role,
        ip_address=extract_ip(request),
        details={"archive_reason": agent.archive_reason} if not was_already_archived else None,
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
