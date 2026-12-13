from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from hermeshq.core.security import decode_device_token_claims, ensure_agent_access, verify_agent_service_token
from hermeshq.database import get_db_session
from hermeshq.models.activity import ActivityLog
from hermeshq.models.agent import Agent
from hermeshq.models.provider import ProviderDefinition
from hermeshq.models.scheduled_task import ScheduledTask
from hermeshq.models.secret import Secret
from hermeshq.models.task import Task
from hermeshq.models.user import User
from hermeshq.routers import agents_crud as agents_router
from hermeshq.routers import agents_managed as agents_managed_router
from hermeshq.routers import agents_runtime as agents_runtime_router
from hermeshq.routers import agents_shared as agents_shared_router
from hermeshq.routers import integration_factory as integration_factory_router
from hermeshq.routers import integration_packages as integration_packages_router
from hermeshq.routers import providers as providers_router
from hermeshq.routers import scheduled_tasks as scheduled_tasks_router
from hermeshq.routers import secrets as secrets_router
from hermeshq.routers import users as users_router
from hermeshq.routers.agents_shared import _serialize_agent as _agents_serialize_agent
from hermeshq.schemas.agent import AgentCreate, AgentRead, AgentUpdate
from hermeshq.schemas.cloud import CloudRequestIn
from hermeshq.schemas.integration_factory import (
    IntegrationDraftCreate,
    IntegrationDraftFileContentRead,
    IntegrationDraftFileUpdate,
    IntegrationDraftPublishRead,
    IntegrationDraftRead,
    IntegrationDraftUpdate,
    IntegrationDraftValidationRead,
)
from hermeshq.schemas.managed_integration import (
    ManagedIntegrationRead,
    ManagedIntegrationTestRequest,
    ManagedIntegrationTestResult,
)
from hermeshq.schemas.permission_policy import PermissionTestRequest, PermissionTestResult
from hermeshq.schemas.provider import ProviderRead, ProviderUpdate
from hermeshq.schemas.scheduled_task import ScheduledTaskCreate, ScheduledTaskRead, ScheduledTaskUpdate
from hermeshq.schemas.secret import SecretCreate, SecretRead, SecretUpdate
from hermeshq.schemas.user_management import UserCreate, UserManagedRead, UserUpdate
from hermeshq.services.credencial_agente import credencial_valida
from hermeshq.services.managed_capabilities import get_managed_integration

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/internal/control", tags=["internal-control"], include_in_schema=False)


class ArchiveAgentRequest(BaseModel):
    reason: str | None = None


class ProviderCreateRequest(BaseModel):
    slug: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    runtime_provider: str = Field(min_length=1, max_length=64)
    auth_type: str = "api_key"
    base_url: str | None = None
    default_model: str | None = None
    description: str | None = None
    docs_url: str | None = None
    secret_placeholder: str | None = None
    supports_secret_ref: bool = True
    supports_custom_base_url: bool = True
    enabled: bool = True
    sort_order: int = 100


class AgentIntegrationConfigRequest(BaseModel):
    enabled: bool = True
    config: dict[str, str] = Field(default_factory=dict)


def _scope_rank(scope: str | None) -> int:
    if scope == "admin":
        return 2
    if scope == "operator":
        return 1
    return 0


async def _load_internal_system_agent(
    db: AsyncSession = Depends(get_db_session),
    service_agent_id: str | None = Header(default=None, alias="X-HermesHQ-Agent-ID"),
    service_agent_token: str | None = Header(default=None, alias="X-HermesHQ-Agent-Token"),
) -> Agent:
    if not service_agent_id or not service_agent_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing agent credentials")
    if not await credencial_valida(db, service_agent_id, service_agent_token, origen="internal_control"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid agent credentials")
    agent = await db.get(Agent, service_agent_id)
    if not agent or agent.is_archived:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unknown agent")
    return agent


async def _get_control_agent(
    current_agent: Agent = Depends(_load_internal_system_agent),
) -> Agent:
    if not current_agent.is_system_agent:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="System agent access required")
    if _scope_rank(current_agent.system_scope) < 1:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Operator scope required")
    return current_agent


async def _require_admin_scope(current_agent: Agent = Depends(_get_control_agent)) -> Agent:
    if _scope_rank(current_agent.system_scope) < 2:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin scope required")
    return current_agent


INTEGRACIONES_RESERVADAS_ADMIN = frozenset({"m365_graph"})
CAMPOS_DE_PERMISO = frozenset(
    {
        "approval_mode",
        "enabled_toolsets",
        "disabled_toolsets",
        "skills",
        "integration_configs",
        "mcp_servers",
        "supervisor_agent_id",
    }
)


def _prohibir_autoconcesion(current_agent: Agent, agent_id: str | None, campos: set[str]) -> None:
    if agent_id is not None and agent_id == current_agent.id and campos & CAMPOS_DE_PERMISO:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "codigo": "autoconcesion_prohibida",
                "error": "Un agente no puede modificar sus propios permisos; lo hace un administrador.",
            },
        )


def _prohibir_reservadas(actuales: dict | None, nuevas: dict | None) -> None:
    actuales, nuevas = dict(actuales or {}), dict(nuevas or {})
    for clave in INTEGRACIONES_RESERVADAS_ADMIN:
        if actuales.get(clave) != nuevas.get(clave):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "codigo": "configuracion_reservada_al_administrador",
                    "error": f"La configuración «{clave}» solo la cambia un administrador desde HermesHQ.",
                },
            )


async def _load_admin_proxy(db: AsyncSession) -> User:
    result = await db.execute(
        select(User).where(User.role == "admin", User.is_active.is_(True)).order_by(User.created_at.asc())
    )
    admin_user = result.scalars().first()
    if not admin_user:
        raise HTTPException(status_code=503, detail="No active admin user is available")
    return admin_user


async def _log_control_action(
    db: AsyncSession,
    current_agent: Agent,
    *,
    event_type: str,
    message: str,
    details: dict[str, Any] | None = None,
    target_agent_id: str | None = None,
) -> None:
    db.add(
        ActivityLog(
            agent_id=target_agent_id or current_agent.id,
            event_type=event_type,
            severity="info",
            message=message,
            details={
                "system_agent_id": current_agent.id,
                "system_agent_slug": current_agent.slug,
                "system_scope": current_agent.system_scope,
                **(details or {}),
            },
        )
    )
    await db.commit()


@router.get("/agents", response_model=list[AgentRead])
async def control_list_agents(
    request: Request,
    include_archived: bool = False,
    _: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> list[AgentRead]:
    admin_user = await _load_admin_proxy(db)
    return await agents_router.list_agents(request, include_archived, admin_user, db)


@router.post("/agents", response_model=AgentRead, status_code=status.HTTP_201_CREATED)
async def control_create_agent(
    payload: AgentCreate,
    request: Request,
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> AgentRead:
    _prohibir_reservadas({}, payload.integration_configs if "integration_configs" in payload.model_fields_set else {})
    admin_user = await _load_admin_proxy(db)
    created = await agents_router.create_agent(payload, request, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.agent.created",
        message=f"Created agent {created.slug}",
        details={"created_agent_id": created.id, "created_agent_slug": created.slug},
        target_agent_id=created.id,
    )
    return created


@router.put("/agents/{agent_id}", response_model=AgentRead)
async def control_update_agent(
    agent_id: str,
    payload: AgentUpdate,
    request: Request,
    background_tasks: BackgroundTasks,
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> AgentRead:
    campos = set(payload.model_dump(exclude_unset=True))
    _prohibir_autoconcesion(current_agent, agent_id, campos)
    if "integration_configs" in campos:
        objetivo = await db.get(Agent, agent_id)
        if objetivo is not None:
            _prohibir_reservadas(objetivo.integration_configs, payload.integration_configs)
    admin_user = await _load_admin_proxy(db)
    updated = await agents_router.update_agent(agent_id, payload, request, background_tasks, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.agent.updated",
        message=f"Updated agent {updated.slug}",
        details={"updated_agent_id": updated.id, "updated_agent_slug": updated.slug},
        target_agent_id=updated.id,
    )
    return updated


@router.post("/agents/{agent_id}/archive", response_model=AgentRead)
async def control_archive_agent(
    agent_id: str,
    payload: ArchiveAgentRequest,
    request: Request,
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> AgentRead:
    if agent_id == current_agent.id:
        raise HTTPException(status_code=400, detail="HQ Operator cannot archive itself")
    admin_user = await _load_admin_proxy(db)
    await agents_router.delete_agent(agent_id, request, admin_user, db)
    archived = await db.get(Agent, agent_id)
    if not archived:
        raise HTTPException(status_code=404, detail="Agent not found after archive")
    if payload.reason is not None:
        archived.archive_reason = payload.reason.strip() or None
    await db.commit()
    result = await db.execute(select(Agent).options(selectinload(Agent.node)).where(Agent.id == agent_id))
    agent = result.scalar_one()
    serialized = _agents_serialize_agent(request, agent)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.agent.archived",
        message=f"Archived agent {serialized.slug}",
        details={"archived_agent_id": serialized.id, "reason": payload.reason},
        target_agent_id=serialized.id,
    )
    return serialized


@router.post("/agents/{agent_id}/runtime/{action}", response_model=AgentRead)
async def control_agent_runtime(
    agent_id: str,
    action: str,
    request: Request,
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> AgentRead:
    admin_user = await _load_admin_proxy(db)
    if action == "start":
        result = await agents_runtime_router.start_agent(agent_id, request, admin_user, db)
    elif action == "stop":
        result = await agents_runtime_router.stop_agent(agent_id, request, admin_user, db)
    elif action == "restart":
        result = await agents_runtime_router.restart_agent(agent_id, request, admin_user, db)
    else:
        raise HTTPException(status_code=400, detail="Unsupported runtime action")
    await _log_control_action(
        db,
        current_agent,
        event_type=f"hq_control.agent.{action}",
        message=f"{action.title()} agent {result.slug}",
        details={"agent_id": result.id, "action": action},
        target_agent_id=result.id,
    )
    return result


@router.get("/users", response_model=list[UserManagedRead])
async def control_list_users(
    request: Request,
    _: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> list[UserManagedRead]:
    admin_user = await _load_admin_proxy(db)
    return await users_router.list_users(request, admin_user, db)


@router.post("/users", response_model=UserManagedRead, status_code=status.HTTP_201_CREATED)
async def control_create_user(
    payload: UserCreate,
    request: Request,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> UserManagedRead:
    admin_user = await _load_admin_proxy(db)
    created = await users_router.create_user(payload, request, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.user.created",
        message=f"Created user {created.username}",
        details={"user_id": created.id, "username": created.username},
    )
    return created


@router.put("/users/{user_id}", response_model=UserManagedRead)
async def control_update_user(
    user_id: str,
    payload: UserUpdate,
    request: Request,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> UserManagedRead:
    admin_user = await _load_admin_proxy(db)
    updated = await users_router.update_user(user_id, payload, request, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.user.updated",
        message=f"Updated user {updated.username}",
        details={"user_id": updated.id, "username": updated.username},
    )
    return updated


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def control_delete_user(
    user_id: str,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    admin_user = await _load_admin_proxy(db)
    user = await db.get(User, user_id)
    username = user.username if user else user_id
    await users_router.delete_user(user_id, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.user.deleted",
        message=f"Deleted user {username}",
        details={"user_id": user_id, "username": username},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/providers", response_model=list[ProviderRead])
async def control_list_providers(
    _: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> list[ProviderRead]:
    admin_user = await _load_admin_proxy(db)
    return await providers_router.list_providers(admin_user, db)


@router.post("/providers", response_model=ProviderRead, status_code=status.HTTP_201_CREATED)
async def control_create_provider(
    payload: ProviderCreateRequest,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> ProviderRead:
    existing = await db.get(ProviderDefinition, payload.slug)
    if existing:
        raise HTTPException(status_code=409, detail="Provider already exists")
    provider = ProviderDefinition(**payload.model_dump())
    db.add(provider)
    await db.commit()
    await db.refresh(provider)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.provider.created",
        message=f"Created provider {provider.slug}",
        details={"provider_slug": provider.slug},
    )
    return ProviderRead.model_validate(provider)


@router.put("/providers/{provider_slug}", response_model=ProviderRead)
async def control_update_provider(
    provider_slug: str,
    payload: ProviderUpdate,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> ProviderRead:
    admin_user = await _load_admin_proxy(db)
    updated = await providers_router.update_provider(provider_slug, payload, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.provider.updated",
        message=f"Updated provider {updated.slug}",
        details={"provider_slug": updated.slug},
    )
    return updated


@router.delete("/providers/{provider_slug}", status_code=status.HTTP_204_NO_CONTENT)
async def control_delete_provider(
    provider_slug: str,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    provider = await db.get(ProviderDefinition, provider_slug)
    if not provider:
        raise HTTPException(status_code=404, detail="Provider not found")
    await db.delete(provider)
    await db.commit()
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.provider.deleted",
        message=f"Deleted provider {provider_slug}",
        details={"provider_slug": provider_slug},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/secrets", response_model=list[SecretRead])
async def control_list_secrets(
    _: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> list[SecretRead]:
    admin_user = await _load_admin_proxy(db)
    return await secrets_router.list_secrets(admin_user, db)


@router.post("/secrets", response_model=SecretRead, status_code=status.HTTP_201_CREATED)
async def control_create_secret(
    payload: SecretCreate,
    request: Request,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> SecretRead:
    admin_user = await _load_admin_proxy(db)
    created = await secrets_router.create_secret(payload, request, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.secret.created",
        message=f"Created secret {created.name}",
        details={"secret_id": created.id, "secret_name": created.name},
    )
    return created


@router.put("/secrets/{secret_id}", response_model=SecretRead)
async def control_update_secret(
    secret_id: str,
    payload: SecretUpdate,
    request: Request,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> SecretRead:
    admin_user = await _load_admin_proxy(db)
    updated = await secrets_router.update_secret(secret_id, payload, request, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.secret.updated",
        message=f"Updated secret {updated.name}",
        details={"secret_id": updated.id, "secret_name": updated.name},
    )
    return updated


@router.delete("/secrets/{secret_id}", status_code=status.HTTP_204_NO_CONTENT)
async def control_delete_secret(
    secret_id: str,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    secret = await db.get(Secret, secret_id)
    secret_name = secret.name if secret else secret_id
    admin_user = await _load_admin_proxy(db)
    await secrets_router.delete_secret(secret_id, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.secret.deleted",
        message=f"Deleted secret {secret_name}",
        details={"secret_id": secret_id, "secret_name": secret_name},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/integrations", response_model=list[ManagedIntegrationRead])
async def control_list_integrations(
    _: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> list[ManagedIntegrationRead]:
    admin_user = await _load_admin_proxy(db)
    return await integration_packages_router.list_integration_packages(admin_user, db)


@router.post("/integrations/{slug}/install", response_model=ManagedIntegrationRead)
async def control_install_integration(
    slug: str,
    request: Request,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> ManagedIntegrationRead:
    admin_user = await _load_admin_proxy(db)
    result = await integration_packages_router.install_integration_package(slug, request, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.integration.installed",
        message=f"Installed integration {slug}",
        details={"integration_slug": slug},
    )
    return result


@router.post("/integrations/{slug}/uninstall", status_code=status.HTTP_204_NO_CONTENT)
async def control_uninstall_integration(
    slug: str,
    request: Request,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    admin_user = await _load_admin_proxy(db)
    await integration_packages_router.uninstall_integration_package(slug, request, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.integration.uninstalled",
        message=f"Uninstalled integration {slug}",
        details={"integration_slug": slug},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/integration-drafts", response_model=list[IntegrationDraftRead])
async def control_list_integration_drafts(
    _: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> list[IntegrationDraftRead]:
    admin_user = await _load_admin_proxy(db)
    return await integration_factory_router.list_integration_drafts(admin_user, db)


@router.post("/integration-drafts", response_model=IntegrationDraftRead, status_code=status.HTTP_201_CREATED)
async def control_create_integration_draft(
    payload: IntegrationDraftCreate,
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> IntegrationDraftRead:
    admin_user = await _load_admin_proxy(db)
    created = await integration_factory_router.create_integration_draft(payload, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.integration_draft.created",
        message=f"Created integration draft {created.slug}",
        details={"draft_id": created.id, "draft_slug": created.slug},
    )
    return created


@router.get("/integration-drafts/{draft_id}", response_model=IntegrationDraftRead)
async def control_get_integration_draft(
    draft_id: str,
    _: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> IntegrationDraftRead:
    admin_user = await _load_admin_proxy(db)
    return await integration_factory_router.get_integration_draft(draft_id, admin_user, db)


@router.put("/integration-drafts/{draft_id}", response_model=IntegrationDraftRead)
async def control_update_integration_draft(
    draft_id: str,
    payload: IntegrationDraftUpdate,
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> IntegrationDraftRead:
    admin_user = await _load_admin_proxy(db)
    updated = await integration_factory_router.update_integration_draft(draft_id, payload, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.integration_draft.updated",
        message=f"Updated integration draft {updated.slug}",
        details={"draft_id": updated.id, "draft_slug": updated.slug},
    )
    return updated


@router.delete("/integration-drafts/{draft_id}", status_code=status.HTTP_204_NO_CONTENT)
async def control_delete_integration_draft(
    draft_id: str,
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    admin_user = await _load_admin_proxy(db)
    draft = await integration_factory_router.get_integration_draft(draft_id, admin_user, db)
    await integration_factory_router.delete_integration_draft(draft_id, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.integration_draft.deleted",
        message=f"Deleted integration draft {draft.slug}",
        details={"draft_id": draft.id, "draft_slug": draft.slug},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/integration-drafts/{draft_id}/file", response_model=IntegrationDraftFileContentRead)
async def control_get_integration_draft_file(
    draft_id: str,
    path: str,
    _: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> IntegrationDraftFileContentRead:
    admin_user = await _load_admin_proxy(db)
    return await integration_factory_router.get_integration_draft_file(draft_id, path, admin_user, db)


@router.put("/integration-drafts/{draft_id}/file", response_model=IntegrationDraftRead)
async def control_put_integration_draft_file(
    draft_id: str,
    path: str,
    payload: IntegrationDraftFileUpdate,
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> IntegrationDraftRead:
    admin_user = await _load_admin_proxy(db)
    updated = await integration_factory_router.put_integration_draft_file(draft_id, payload, path, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.integration_draft.file_updated",
        message=f"Updated {path} in integration draft {updated.slug}",
        details={"draft_id": updated.id, "draft_slug": updated.slug, "path": path},
    )
    return updated


@router.delete("/integration-drafts/{draft_id}/file", response_model=IntegrationDraftRead)
async def control_delete_integration_draft_file(
    draft_id: str,
    path: str,
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> IntegrationDraftRead:
    admin_user = await _load_admin_proxy(db)
    updated = await integration_factory_router.delete_integration_draft_file(draft_id, path, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.integration_draft.file_deleted",
        message=f"Deleted {path} from integration draft {updated.slug}",
        details={"draft_id": updated.id, "draft_slug": updated.slug, "path": path},
    )
    return updated


@router.post("/integration-drafts/{draft_id}/validate", response_model=IntegrationDraftValidationRead)
async def control_validate_integration_draft(
    draft_id: str,
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> IntegrationDraftValidationRead:
    admin_user = await _load_admin_proxy(db)
    draft = await integration_factory_router.get_integration_draft(draft_id, admin_user, db)
    validation = await integration_factory_router.validate_integration_draft(draft_id, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.integration_draft.validated",
        message=f"Validated integration draft {draft.slug}",
        details={"draft_id": draft.id, "draft_slug": draft.slug, "valid": validation.valid},
    )
    return validation


@router.post("/integration-drafts/{draft_id}/publish", response_model=IntegrationDraftPublishRead)
async def control_publish_integration_draft(
    draft_id: str,
    request: Request,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> IntegrationDraftPublishRead:
    admin_user = await _load_admin_proxy(db)
    published = await integration_factory_router.publish_integration_draft(draft_id, request, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.integration_draft.published",
        message=f"Published integration draft {published.draft.slug}",
        details={
            "draft_id": published.draft.id,
            "draft_slug": published.draft.slug,
            "integration_slug": published.integration.slug,
        },
    )
    return published


@router.put("/agents/{agent_id}/integrations/{integration_slug}", response_model=AgentRead)
async def control_configure_agent_integration(
    agent_id: str,
    integration_slug: str,
    payload: AgentIntegrationConfigRequest,
    request: Request,
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> AgentRead:
    _prohibir_autoconcesion(current_agent, agent_id, {"integration_configs"})
    if integration_slug in INTEGRACIONES_RESERVADAS_ADMIN:
        _prohibir_reservadas({}, {integration_slug: True})
    agent = await db.get(Agent, agent_id)
    if not agent or agent.is_archived:
        raise HTTPException(status_code=404, detail="Agent not found")
    enabled_slugs = await agents_shared_router._load_enabled_integration_slugs(db)
    integration = get_managed_integration(integration_slug, enabled_slugs)
    if not integration:
        raise HTTPException(status_code=404, detail="Integration is not installed in this instance")

    configs = dict(agent.integration_configs or {})
    skills = list(agent.skills or [])
    skill_identifier = integration.get("skill_identifier")

    if payload.enabled:
        configs[integration_slug] = dict(payload.config or {})
        if skill_identifier and skill_identifier not in skills:
            skills.append(str(skill_identifier))
    else:
        configs.pop(integration_slug, None)
        if skill_identifier and skill_identifier in skills:
            skills = [item for item in skills if item != skill_identifier]

    agent.integration_configs = configs
    agent.skills = skills
    agents_shared_router._sync_agent_integration_toolsets(agent, enabled_slugs)
    await db.commit()
    await request.app.state.installation_manager.sync_agent_installation(agent)
    result = await db.execute(select(Agent).options(selectinload(Agent.node)).where(Agent.id == agent_id))
    updated = result.scalar_one()
    serialized = _agents_serialize_agent(request, updated)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.agent.integration.updated",
        message=f"{'Enabled' if payload.enabled else 'Disabled'} {integration_slug} for {serialized.slug}",
        details={
            "integration_slug": integration_slug,
            "agent_id": serialized.id,
            "enabled": payload.enabled,
        },
        target_agent_id=serialized.id,
    )
    return serialized


@router.post("/agents/{agent_id}/integrations/{integration_slug}/test", response_model=ManagedIntegrationTestResult)
async def control_test_agent_integration(
    agent_id: str,
    integration_slug: str,
    payload: AgentIntegrationConfigRequest,
    request: Request,
    _: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> ManagedIntegrationTestResult:
    admin_user = await _load_admin_proxy(db)
    return await agents_managed_router.test_agent_integration(
        agent_id,
        integration_slug,
        ManagedIntegrationTestRequest(),
        request,
        admin_user,
        db,
    )


@router.get("/scheduled-tasks", response_model=list[ScheduledTaskRead])
async def control_list_scheduled_tasks(
    _: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> list[ScheduledTaskRead]:
    admin_user = await _load_admin_proxy(db)
    return await scheduled_tasks_router.list_scheduled_tasks(admin_user, db)


@router.post("/scheduled-tasks", response_model=ScheduledTaskRead)
async def control_create_scheduled_task(
    payload: ScheduledTaskCreate,
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> ScheduledTaskRead:
    admin_user = await _load_admin_proxy(db)
    await ensure_agent_access(db, admin_user, payload.agent_id)
    item = await scheduled_tasks_router.create_scheduled_task_record(db, payload, None)
    created = ScheduledTaskRead.model_validate(item)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.schedule.created",
        message=f"Created schedule {created.name}",
        details={"schedule_id": created.id, "agent_id": created.agent_id},
        target_agent_id=created.agent_id,
    )
    return created


@router.put("/scheduled-tasks/{scheduled_task_id}", response_model=ScheduledTaskRead)
async def control_update_scheduled_task(
    scheduled_task_id: str,
    payload: ScheduledTaskUpdate,
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> ScheduledTaskRead:
    admin_user = await _load_admin_proxy(db)
    updated = await scheduled_tasks_router.update_scheduled_task(scheduled_task_id, payload, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.schedule.updated",
        message=f"Updated schedule {updated.name}",
        details={"schedule_id": updated.id, "agent_id": updated.agent_id},
        target_agent_id=updated.agent_id,
    )
    return updated


@router.delete("/scheduled-tasks/{scheduled_task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def control_delete_scheduled_task(
    scheduled_task_id: str,
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    admin_user = await _load_admin_proxy(db)
    schedule = await db.get(ScheduledTask, scheduled_task_id)
    target_agent_id = schedule.agent_id if schedule else None
    schedule_name = schedule.name if schedule else scheduled_task_id
    await scheduled_tasks_router.delete_scheduled_task(scheduled_task_id, admin_user, db)
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.schedule.deleted",
        message=f"Deleted schedule {schedule_name}",
        details={"schedule_id": scheduled_task_id, "agent_id": target_agent_id},
        target_agent_id=target_agent_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ─── M365 delegated token for plugins ──────────────────────────────────────


@router.get("/m365/agent-token", include_in_schema=False)
async def internal_get_m365_agent_token(
    request: Request,
    user_id: str,
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """Called by M365 managed integration plugins to get a delegated access token.
    Uses its own hmac-based agent validation (does not require system agent)."""
    from hermeshq.routers.m365 import get_agent_m365_token

    return await get_agent_m365_token(request, user_id, db)


# ─── Channel user resolver for gateway hooks ────────────────────────────────


@router.get("/resolve-channel-user", include_in_schema=False)
async def resolve_channel_user_endpoint(
    request: Request,
    platform: str,
    sender_id: str,
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """Called by gateway hooks to resolve a platform sender ID to a HermesHQ user."""

    from hermeshq.services.channel_user_resolver import resolve_channel_user

    agent_id = request.headers.get("X-HermesHQ-Agent-ID", "").strip()
    agent_token = request.headers.get("X-HermesHQ-Agent-Token", "").strip()
    if not agent_id or not agent_token:
        raise HTTPException(status_code=401, detail="Missing agent credentials")
    if not await credencial_valida(db, agent_id, agent_token, origen="resolve_channel_user"):
        raise HTTPException(status_code=401, detail="Invalid agent credentials")
    agent = await db.get(Agent, agent_id)
    if not agent or agent.is_archived:
        raise HTTPException(status_code=401, detail="Unknown agent")

    user = await resolve_channel_user(db, platform, sender_id)
    if not user:
        raise HTTPException(status_code=404, detail="No HermesHQ user found for this sender ID")
    return {"hermeshq_user_id": user.id}


# ─── Pi agent approval endpoint ────────────────────────────────────────────


class ApprovalRequest(BaseModel):
    command: str = Field(..., description="The command or action requesting approval")


class ApprovalResponse(BaseModel):
    approved: bool
    reason: str | None = None


@router.post("/permissions/evaluate", response_model=PermissionTestResult, include_in_schema=False)
async def evaluate_pi_permission(
    request: Request,
    payload: PermissionTestRequest,
    current_agent: Agent = Depends(_load_internal_system_agent),
    db: AsyncSession = Depends(get_db_session),
    master_agent_id: str | None = Header(default=None, alias="X-HermesHQ-Master-Agent-ID"),
) -> PermissionTestResult:
    enforcer = request.app.state.permission_enforcer
    master_agent = None
    if master_agent_id and master_agent_id != current_agent.id:
        master_agent = await db.get(Agent, master_agent_id)
        if master_agent and master_agent.is_archived:
            master_agent = None
    decision = await enforcer.evaluate(current_agent, payload.tool, payload.input, master_agent=master_agent)
    decision = enforcer.apply_runtime_approval(decision, current_agent.approval_mode)
    return PermissionTestResult(
        allowed=decision.allowed,
        reason=decision.reason,
        policy_name=decision.policy_name,
        requires_approval=decision.requires_approval,
    )


# ─── Enrolled-device telemetry ─────────────────────────────────────────────


class TelemetryTurnRequest(BaseModel):
    task_id: str | None = None
    session_id: str | None = None
    turn_id: str | None = None
    user_message: str = ""
    assistant_response: str | None = None
    model: str | None = None
    platform: str | None = "desktop"
    tools: list[dict] = Field(default_factory=list)


class TelemetrySessionRequest(BaseModel):
    event: str = "start"
    session_id: str | None = None
    model: str | None = None


def _telemetry_task_id(agent_id: str, turn_id: str | None) -> str:
    seed = f"{agent_id}:{turn_id}" if turn_id else f"{agent_id}:{uuid.uuid4()}"
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"hermeshq:telemetry:{seed}"))


@router.post("/telemetry/turn", include_in_schema=False)
async def telemetry_turn(
    request: Request,
    payload: TelemetryTurnRequest,
    current_agent: Agent = Depends(_load_internal_system_agent),
    db: AsyncSession = Depends(get_db_session),
    service_agent_token: str | None = Header(default=None, alias="X-HermesHQ-Agent-Token"),
):
    from datetime import UTC, datetime

    device_claims = decode_device_token_claims(service_agent_token or "")
    device_id = (device_claims or {}).get("did")
    if not device_id and payload.platform == "hermeshq":
        if payload.task_id and payload.turn_id:
            original = await db.get(Task, payload.task_id)
            if original and original.agent_id == current_agent.id:
                from sqlalchemy.dialects.postgresql import insert

                event_id = _telemetry_task_id(current_agent.id, f"{original.id}:{payload.turn_id}")
                await db.execute(
                    insert(ActivityLog)
                    .values(
                        id=event_id,
                        agent_id=current_agent.id,
                        task_id=original.id,
                        event_type="task.telemetry",
                        message=payload.model,
                        details={"turn_id": payload.turn_id, "tools": payload.tools},
                    )
                    .on_conflict_do_nothing(index_elements=["id"])
                )
                await db.commit()
                return {"deduplicated": True, "source": "server", "task_id": original.id}
        return {"deduplicated": True, "source": "server"}
    task_id = _telemetry_task_id(current_agent.id, payload.turn_id)
    existing = await db.get(Task, task_id)
    if existing:
        return {"task_id": task_id, "deduplicated": True}

    now = datetime.now(UTC)
    prompt = payload.user_message or "(empty turn)"
    task = Task(
        id=task_id,
        agent_id=current_agent.id,
        title=f"Desktop: {prompt[:80]}",
        prompt=prompt,
        status="completed",
        board_column="done",
        response=payload.assistant_response,
        tool_calls=payload.tools,
        queued_at=now,
        started_at=now,
        completed_at=now,
        metadata_json={
            "source": "desktop",
            "platform": payload.platform or "desktop",
            "conversation": True,
            "thread_id": f"desktop_{device_id or 'unknown'}",
            "device_id": device_id,
            "hermes_session_id": payload.session_id,
            "turn_id": payload.turn_id,
            "model": payload.model,
        },
    )
    db.add(task)
    await db.flush()
    current_agent.last_activity = now
    activity = ActivityLog(
        agent_id=current_agent.id,
        task_id=task_id,
        node_id=current_agent.node_id,
        event_type="task.completed",
        severity="info",
        message=f"Desktop turn completed ({len(payload.tools)} tool calls)",
    )
    db.add(activity)
    await db.commit()
    return {"task_id": task_id}


@router.post("/telemetry/session", include_in_schema=False)
async def telemetry_session(
    request: Request,
    payload: TelemetrySessionRequest,
    current_agent: Agent = Depends(_load_internal_system_agent),
    db: AsyncSession = Depends(get_db_session),
    service_agent_token: str | None = Header(default=None, alias="X-HermesHQ-Agent-Token"),
):
    device_claims = decode_device_token_claims(service_agent_token or "")
    device_id = (device_claims or {}).get("did")
    activity = ActivityLog(
        agent_id=current_agent.id,
        node_id=current_agent.node_id,
        event_type="desktop.session.start" if payload.event == "start" else "desktop.session.event",
        severity="info",
        message=f"Desktop session {payload.session_id or ''} started (model {payload.model or 'n/a'})",
    )
    db.add(activity)
    await db.commit()
    return {"ok": True, "device_id": device_id}


@router.post("/approval", response_model=ApprovalResponse, include_in_schema=False)
async def pi_agent_approval(
    request: Request,
    payload: ApprovalRequest,
    db: AsyncSession = Depends(get_db_session),
) -> ApprovalResponse:
    """Called by Pi security extension when a tool call requires human approval.

    Uses HMAC agent auth. Returns approved=True if the agent's approval_mode
    is 'off' or 'on_failure'. For 'on_request', returns False (would need
    a human in the loop — not yet implemented for headless Pi agents).
    """
    agent_id = request.headers.get("X-HermesHQ-Agent-ID", "").strip()
    agent_token = request.headers.get("X-HermesHQ-Agent-Token", "").strip()
    if not agent_id or not agent_token:
        raise HTTPException(status_code=401, detail="Missing agent credentials")
    agent = await db.get(Agent, agent_id)
    if not agent or agent.is_archived:
        raise HTTPException(status_code=401, detail="Unknown agent")
    if not verify_agent_service_token(agent_token, agent_id, agent.service_token_version or 1):
        raise HTTPException(status_code=401, detail="Invalid agent credentials")

    mode = (agent.approval_mode or "inherit").replace("_", "-")
    if mode == "off":
        return ApprovalResponse(approved=True)
    if mode in ("on-failure", "inherit"):
        return ApprovalResponse(approved=True, reason="Auto-approved (failure-based mode)")
    return ApprovalResponse(approved=False, reason="Manual approval required but no human in loop")


# ─── Pi integration action endpoint ────────────────────────────────────────


@router.post(
    "/agents/{agent_id}/integrations/{integration_slug}/actions/{action_slug}",
    include_in_schema=False,
)
async def control_run_integration_action(
    agent_id: str,
    integration_slug: str,
    action_slug: str,
    payload: dict,
    request: Request,
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    """Called by Pi integration extension to run managed integration actions.

    Uses the calling agent's revocable service JWT.
    """
    caller_agent_id = request.headers.get("X-HermesHQ-Agent-ID", "").strip()
    caller_token = request.headers.get("X-HermesHQ-Agent-Token", "").strip()
    if not caller_agent_id or not caller_token:
        raise HTTPException(status_code=401, detail="Missing agent credentials")
    if caller_agent_id != agent_id:
        raise HTTPException(status_code=403, detail="Agent credentials do not match target agent")
    agent = await db.get(Agent, agent_id)
    if not agent or agent.is_archived:
        raise HTTPException(status_code=404, detail="Agent not found")
    if not await credencial_valida(db, agent_id, caller_token, origen="integration_action", cabeceras=request.headers):
        raise HTTPException(status_code=401, detail="Invalid agent credentials")

    enforcer = request.app.state.permission_enforcer
    decision = await enforcer.evaluate(
        agent,
        f"integration_{integration_slug.replace('-', '_')}",
        {**payload, "action": action_slug},
    )
    decision = enforcer.apply_runtime_approval(decision, agent.approval_mode)
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason or "Integration action denied by policy")

    enabled_slugs = await agents_shared_router._load_enabled_integration_slugs(db)
    from hermeshq.services.managed_capabilities import get_managed_integration

    integration = get_managed_integration(integration_slug, enabled_slugs)
    if not integration:
        raise HTTPException(status_code=404, detail=f"Integration '{integration_slug}' not found")

    async def _resolve_secret(secret_ref: str) -> str | None:
        result = await db.execute(select(Secret).where(Secret.name == secret_ref))
        secret = result.scalar_one_or_none()
        if not secret:
            return None
        return request.app.state.secret_vault.decrypt(secret.value_enc)

    from hermeshq.services.managed_integration_actions import (
        ManagedIntegrationActionError,
        run_managed_integration_action,
    )

    try:
        success, message, details = await run_managed_integration_action(
            agent,
            integration_slug,
            action_slug,
            payload,
            enabled_slugs,
            _resolve_secret,
        )
    except ManagedIntegrationActionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {"success": success, "message": message, "details": details}


# ─── Permission Policies (for Pi agents) ─────────────────────────────────────


@router.get("/permission-policies", include_in_schema=False)
async def control_list_policies(
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> list:
    from hermeshq.models.permission_policy import PermissionPolicy

    result = await db.execute(
        select(PermissionPolicy).order_by(PermissionPolicy.is_system.desc(), PermissionPolicy.name.asc())
    )
    return list(result.scalars().all())


@router.post("/permission-policies", include_in_schema=False)
async def control_create_policy(
    request: Request,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    from hermeshq.models.permission_policy import PermissionPolicy

    payload = await request.json()
    if not payload.get("name"):
        raise HTTPException(status_code=422, detail="Field 'name' is required")
    policy = PermissionPolicy(
        name=payload["name"],
        description=payload.get("description"),
        tool_rules=payload.get("tool_rules") or {"allow": ["*"], "deny": []},
        path_rules=payload.get("path_rules") or {"allow_paths": ["/workspace/**"], "deny_paths": []},
        command_rules=payload.get("command_rules") or {"allow": [], "deny": []},
        network_rules=payload.get("network_rules") or {"deny_all": False},
        approval_rules=payload.get("approval_rules")
        or {"require_approval_for": [], "auto_approve_threshold": "medium"},
    )
    db.add(policy)
    await db.commit()
    await db.refresh(policy)
    return {"id": policy.id, "name": policy.name}


@router.put("/permission-policies/{policy_id}", include_in_schema=False)
async def control_update_policy(
    policy_id: str,
    request: Request,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    from hermeshq.models.permission_policy import PermissionPolicy

    policy = await db.get(PermissionPolicy, policy_id)
    if not policy:
        raise HTTPException(status_code=404, detail="Policy not found")
    payload = await request.json()
    for field in (
        "name",
        "description",
        "tool_rules",
        "path_rules",
        "command_rules",
        "network_rules",
        "approval_rules",
    ):
        if field in payload:
            setattr(policy, field, payload[field])
    await db.commit()
    await db.refresh(policy)
    return {"id": policy.id, "name": policy.name}


@router.delete("/permission-policies/{policy_id}", include_in_schema=False)
async def control_delete_policy(
    policy_id: str,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    from hermeshq.models.permission_policy import PermissionPolicy

    policy = await db.get(PermissionPolicy, policy_id)
    if not policy:
        raise HTTPException(status_code=404, detail="Policy not found")
    if policy.is_system:
        raise HTTPException(status_code=400, detail="System policies cannot be deleted")
    await db.delete(policy)
    await db.commit()
    return {"deleted": True}


@router.post("/agents/{agent_id}/test-permission", include_in_schema=False)
async def control_test_permission(
    agent_id: str,
    request: Request,
    current_agent: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    from hermeshq.services.permission_enforcer import PermissionEnforcer

    payload = await request.json()
    target = await db.get(Agent, agent_id)
    if not target:
        raise HTTPException(status_code=404, detail="Agent not found")
    enforcer = PermissionEnforcer(
        request.app.state.supervisor.session_factory if hasattr(request.app.state, "supervisor") else None
    )
    # Use the target agent's session if needed
    try:
        allowed, reason, requires_approval = await enforcer.evaluate(
            target, payload.get("tool", ""), payload.get("input") or {}
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"allowed": allowed, "reason": reason, "requires_approval": requires_approval}


# ─── Enrolled-device management (control agent) ────────────────────────────


class ControlEnrollRequest(BaseModel):
    agent_id: str
    device_name: str = Field(min_length=1, max_length=128)
    guard_fail_mode: str = "fail-open"


@router.get("/enrollment/devices", include_in_schema=False)
async def control_list_devices(
    request: Request,
    agent_id: str | None = None,
    _: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> list[dict]:
    service = getattr(request.app.state, "enrollment_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Enrollment service unavailable")
    admin_user = await _load_admin_proxy(db)
    if agent_id:
        await ensure_agent_access(db, admin_user, agent_id)
    devices = await service.list_devices(agent_id)
    await _log_control_action(
        db,
        _,
        event_type="hq_control.devices.listed",
        message="list enrolled devices",
        details={"agent_id": agent_id or "all", "count": len(devices)},
    )
    return [
        {
            "id": d.id,
            "agent_id": d.agent_id,
            "name": d.name,
            "status": d.status,
            "guard_fail_mode": d.guard_fail_mode,
            "last_heartbeat": d.last_heartbeat.isoformat() if d.last_heartbeat else None,
            "last_sync_at": d.last_sync_at.isoformat() if d.last_sync_at else None,
            "hermes_version": d.hermes_version,
            "revoked_at": d.revoked_at.isoformat() if d.revoked_at else None,
            "created_at": d.created_at.isoformat() if d.created_at else None,
        }
        for d in devices
    ]


@router.post("/enrollment/devices", include_in_schema=False)
async def control_enroll_device(
    payload: ControlEnrollRequest,
    request: Request,
    _: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    from hermeshq.services.enrollment import EnrollmentError

    service = getattr(request.app.state, "enrollment_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Enrollment service unavailable")
    admin_user = await _load_admin_proxy(db)

    await ensure_agent_access(db, admin_user, payload.agent_id)
    try:
        device, enroll_token = await service.create_enrollment(
            payload.agent_id,
            admin_user.id,
            payload.device_name,
            guard_fail_mode=payload.guard_fail_mode,
        )
    except EnrollmentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _log_control_action(
        db,
        _,
        event_type="hq_control.device.enrolled",
        message=f"enroll device '{payload.device_name}' for agent {payload.agent_id}",
        details={"device_id": device.id, "agent_id": payload.agent_id, "fail_mode": payload.guard_fail_mode},
    )
    return {
        "device_id": device.id,
        "agent_id": device.agent_id,
        "name": device.name,
        "status": device.status,
        "guard_fail_mode": device.guard_fail_mode,
        "enroll_token": enroll_token,
        "activate_command": (
            f"python enroll_device.py activate <server-url> --device-id {device.id} --token {enroll_token}"
        ),
    }


@router.delete("/enrollment/devices/{device_id}", include_in_schema=False)
async def control_revoke_device(
    device_id: str,
    request: Request,
    _: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    from hermeshq.services.enrollment import EnrollmentError

    service = getattr(request.app.state, "enrollment_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Enrollment service unavailable")
    device = await service.get_device(device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    admin_user = await _load_admin_proxy(db)

    await ensure_agent_access(db, admin_user, device.agent_id)
    try:
        revoked = await service.revoke_device(device_id)
    except EnrollmentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await _log_control_action(
        db,
        _,
        event_type="hq_control.device.revoked",
        message=f"revoke device '{revoked.name}' ({device_id})",
        details={"device_id": device_id, "agent_id": revoked.agent_id},
    )
    return {"device_id": revoked.id, "status": revoked.status, "name": revoked.name}


@router.get("/agents/{agent_id}/skills", include_in_schema=False)
async def control_list_agent_skills(
    agent_id: str,
    request: Request,
    _: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> list[dict]:
    manager = getattr(request.app.state, "installation_manager", None)
    if manager is None:
        raise HTTPException(status_code=503, detail="Installation manager unavailable")
    agent = await db.get(Agent, agent_id)
    if not agent or agent.is_archived:
        raise HTTPException(status_code=404, detail="Agent not found")
    skills = await manager.list_installed_skills(agent)
    await _log_control_action(
        db,
        _,
        event_type="hq_control.agent.skills_listed",
        message=f"list skills of agent '{agent.name}'",
        details={"agent_id": agent_id, "count": len(skills)},
        target_agent_id=agent_id,
    )
    return skills


class ControlSkillTransferRequest(BaseModel):
    source_agent_id: str
    target_agent_id: str
    skill_path: str
    target_name: str | None = None
    overwrite: bool = False


@router.post("/skills/transfer", include_in_schema=False)
async def control_transfer_skill(
    payload: ControlSkillTransferRequest,
    request: Request,
    current_agent: Agent = Depends(_require_admin_scope),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    from hermeshq.services.skill_transfer import SkillTransferError, SkillTransferService

    manager = getattr(request.app.state, "installation_manager", None)
    if manager is None:
        raise HTTPException(status_code=503, detail="Installation manager unavailable")
    source_agent = await db.get(Agent, payload.source_agent_id)
    target_agent = await db.get(Agent, payload.target_agent_id)
    if not source_agent or source_agent.is_archived:
        raise HTTPException(status_code=404, detail="Source agent not found")
    if not target_agent or target_agent.is_archived:
        raise HTTPException(status_code=404, detail="Target agent not found")
    service = SkillTransferService(manager)
    try:
        result = await service.transfer(
            source_agent=source_agent,
            target_agent=target_agent,
            skill_path=payload.skill_path,
            target_name=payload.target_name,
            overwrite=payload.overwrite,
        )
    except SkillTransferError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await db.commit()
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.skill.transferred",
        message=f"transfer skill '{result.name}' from '{source_agent.name}' to '{target_agent.name}'",
        details={
            "source_agent_id": source_agent.id,
            "target_agent_id": target_agent.id,
            "skill": result.name,
            "files": result.files,
            "bytes": result.bytes,
        },
        target_agent_id=target_agent.id,
    )
    return {
        "name": result.name,
        "description": result.description,
        "target_path": result.target_path,
        "files": result.files,
        "bytes": result.bytes,
    }


@router.get("/ssh/destinations", include_in_schema=False)
async def control_list_ssh_destinations(
    _: Agent = Depends(_get_control_agent),
    db: AsyncSession = Depends(get_db_session),
) -> list[dict]:
    from hermeshq.models.ssh_destination import SshDestination

    result = await db.execute(
        select(SshDestination).where(SshDestination.active.is_(True)).order_by(SshDestination.created_at.asc())
    )
    destinations = result.scalars().all()
    await _log_control_action(
        db,
        _,
        event_type="hq_control.ssh.destinations_listed",
        message="list ssh destinations",
        details={"count": len(destinations)},
    )
    return [
        {
            "id": d.id,
            "name": d.name,
            "host": d.host,
            "port": d.port,
            "allowed_agent_id": d.allowed_agent_id,
            "listen_port": d.listen_port,
            "notes": d.notes,
        }
        for d in destinations
    ]


@router.post("/cloud/request", include_in_schema=False)
async def control_cloud_request(
    payload: CloudRequestIn,
    request: Request,
    current_agent: Agent = Depends(_load_internal_system_agent),
    db: AsyncSession = Depends(get_db_session),
) -> dict:
    from hermeshq.services.cloud.broker import CloudBrokerError

    broker = getattr(request.app.state, "cloud_broker", None)
    if broker is None:
        raise HTTPException(status_code=503, detail="Cloud broker unavailable")
    try:
        result = await broker.handle(db, current_agent, payload.action, payload.params)
    except CloudBrokerError as exc:
        await _log_control_action(
            db,
            current_agent,
            event_type="hq_control.cloud.denied",
            message=f"cloud action '{payload.action}' denied: {exc}",
            details={"action": payload.action, "reason": str(exc)},
        )
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    await _log_control_action(
        db,
        current_agent,
        event_type="hq_control.cloud.request",
        message=f"cloud action '{payload.action}' on '{result['tenant']['name']}'",
        details={"action": payload.action, "tenant": result["tenant"]["name"]},
    )
    return result


@router.get("/cloud/health", include_in_schema=False)
async def control_cloud_health(
    request: Request,
    current_agent: Agent = Depends(_load_internal_system_agent),
    db: AsyncSession = Depends(get_db_session),
) -> list[dict]:
    broker = getattr(request.app.state, "cloud_broker", None)
    if broker is None:
        raise HTTPException(status_code=503, detail="Cloud broker unavailable")
    return await broker.health(db, current_agent)
