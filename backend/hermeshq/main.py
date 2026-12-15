import asyncio
import base64
import contextlib
import json
import logging
import shutil
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from starlette.websockets import WebSocketState

from hermeshq.config import get_settings
from hermeshq.core.csrf import CSRFMiddleware
from hermeshq.core.events import EventAudience, EventBroker
from hermeshq.core.proceso_seguro import comando_protegido, proteger_proceso
from hermeshq.core.public_chat_cors import PublicChatCORSMiddleware
from hermeshq.core.security import get_accessible_agent_ids, get_websocket_user, hash_password, is_admin
from hermeshq.database import AsyncSessionLocal, init_database
from hermeshq.models import ActivityLog, Agent, AppSettings, Node, ProviderDefinition, TerminalSession, User
from hermeshq.routers import (
    agent_builder,
    agents,
    aprobaciones,
    attachments,
    audit,
    auth,
    backup,
    capability_requests,
    comms,
    dashboard,
    desktop_gateway,
    enrollment,
    hermes_versions,
    integration_factory,
    integration_packages,
    internal_agents,
    internal_control,
    logs,
    m365,
    managed_integrations,
    mcp_access,
    mcp_server,
    messaging_channels,
    mobile,
    nodes,
    oidc_admin,
    permission_policies,
    providers,
    runtime_ledger,
    runtime_profiles,
    scheduled_tasks,
    secrets,
    skills,
    tasks,
    templates,
    terminal_sessions,
    users,
    voice,
    webhooks,
)
from hermeshq.routers import settings as settings_router
from hermeshq.routers.board import router as board_router
from hermeshq.routers.board_control import control_router as board_control_router
from hermeshq.routers.board_internal import internal_router as board_internal_router
from hermeshq.routers.bot_channels import canales_router as bot_channels_router
from hermeshq.routers.bot_channels import identidades_router as channel_identities_router
from hermeshq.routers.cloud import router as cloud_router
from hermeshq.routers.public_chat import management_router as public_chat_management_router
from hermeshq.routers.public_chat import public_router as public_chat_router
from hermeshq.routers.public_chat_test_page import router as public_chat_test_router
from hermeshq.routers.public_chat_widget import router as public_chat_widget_router
from hermeshq.routers.ssh_destinations import router as ssh_destinations_router
from hermeshq.schemas.common import HealthResponse
from hermeshq.services import board_assigner
from hermeshq.services.agent_identity import derive_agent_identity
from hermeshq.services.agent_supervisor import AgentSupervisor
from hermeshq.services.comms_router import CommsRouter
from hermeshq.services.desktop_gateway import DesktopGatewayService
from hermeshq.services.egress_allowlist import effective_allowlist, push_allowlist_to_runner
from hermeshq.services.enrollment import EnrollmentService
from hermeshq.services.enterprise_gateway_manager import EnterpriseGatewayManager
from hermeshq.services.gateway_supervisor import GatewaySupervisor
from hermeshq.services.hermes_installation import HermesInstallationManager
from hermeshq.services.hermes_runtime import HermesRuntime
from hermeshq.services.hermes_version_manager import HermesVersionManager
from hermeshq.services.instance_backup import InstanceBackupService
from hermeshq.services.mobile import push_loop
from hermeshq.services.permission_enforcer import PermissionEnforcer
from hermeshq.services.provider_catalog import BUILTIN_PROVIDERS, normalize_runtime_provider, seed_provider_defaults
from hermeshq.services.pty_manager import PTYManager
from hermeshq.services.public_chat_service import PublicChatService
from hermeshq.services.runtime_profiles import (
    missing_standard_skills,
    normalize_runtime_profile_slug,
    teams_for_mail_agents,
    terminal_allowed_for_profile,
    toolsets_heredados,
)
from hermeshq.services.runtime_runner_client import RuntimeRunnerClient
from hermeshq.services.scheduler import SchedulerService
from hermeshq.services.secret_vault import SecretVault, build_vault_from_settings
from hermeshq.services.workspace_manager import WorkspaceManager
from hermeshq.versioning import get_app_version

logger = logging.getLogger(__name__)

settings = get_settings()
proteger_proceso()
DEFAULT_ENABLED_INTEGRATION_PACKAGES = (
    "voice-edge",
    "voice-local",
)


async def bootstrap_defaults(secret_vault: SecretVault | None = None) -> None:
    import secrets as _secrets

    from hermeshq.models.oidc_provider import OidcProvider
    from hermeshq.services.auxiliary_models import migrate_auxiliary_models
    from hermeshq.services.secret_vault import encrypt_value, is_encrypted_value

    admin_password = settings.admin_password
    if not admin_password or not admin_password.strip():
        if not settings.debug:
            raise RuntimeError("ADMIN_PASSWORD must be configured before the initial administrator is created")
        admin_password = _secrets.token_urlsafe(16)
        logger.warning("Using an ephemeral development-only administrator password")

    async with AsyncSessionLocal() as session:
        user_result = await session.execute(select(User).where(User.username == settings.admin_username))
        admin_user = user_result.scalar_one_or_none()
        if not admin_user:
            session.add(
                User(
                    username=settings.admin_username,
                    display_name=settings.admin_display_name,
                    password_hash=hash_password(admin_password),
                    role="admin",
                    is_active=True,
                )
            )
        else:
            admin_user.role = "admin"
            admin_user.is_active = True
        node_result = await session.execute(select(Node).where(Node.name == "Local Runtime"))
        if not node_result.scalar_one_or_none():
            session.add(
                Node(
                    name="Local Runtime",
                    hostname="localhost",
                    node_type="local",
                    status="online",
                    system_info={"runtime": "local", "mode": "strict"},
                )
            )
        settings_row = await session.get(AppSettings, "default")
        if not settings_row:
            settings_row = AppSettings(id="default")
            session.add(settings_row)
        else:
            if settings_row.default_hermes_version == "bundled":
                settings_row.default_hermes_version = None
            normalized_default_provider = normalize_runtime_provider(settings_row.default_provider)
            if normalized_default_provider != settings_row.default_provider:
                settings_row.default_provider = normalized_default_provider
            if secret_vault and settings_row.resend_api_key and not is_encrypted_value(settings_row.resend_api_key):
                settings_row.resend_api_key = encrypt_value(secret_vault, settings_row.resend_api_key)
        enabled_packages = [
            slug for slug in (settings_row.enabled_integration_packages or []) if isinstance(slug, str) and slug.strip()
        ]
        for slug in DEFAULT_ENABLED_INTEGRATION_PACKAGES:
            if slug not in enabled_packages:
                enabled_packages.append(slug)
        settings_row.enabled_integration_packages = enabled_packages
        for payload in BUILTIN_PROVIDERS:
            provider = await session.get(ProviderDefinition, payload["slug"])
            if not provider:
                session.add(ProviderDefinition(**payload))
            else:
                seed_provider_defaults(provider, payload)
                if provider.slug == "kimi-coding":
                    normalized_kimi_url = (provider.base_url or "").strip().rstrip("/")
                    if normalized_kimi_url in {
                        "https://api.kimi.com/coding",
                        "https://api.moonshot.ai/v1",
                    }:
                        provider.base_url = "https://api.kimi.com/coding/v1"
                    if (provider.default_model or "").strip() in {"kimi-for-coding", "kimi-k2-turbo-preview"}:
                        provider.default_model = "kimi-k2.5"
        obsolete_openai_oauth = await session.get(ProviderDefinition, "openai-oauth")
        if obsolete_openai_oauth:
            await session.delete(obsolete_openai_oauth)
        if secret_vault:
            oidc_result = await session.execute(select(OidcProvider))
            for oidc_provider in oidc_result.scalars().all():
                if oidc_provider.client_secret and not is_encrypted_value(oidc_provider.client_secret):
                    oidc_provider.client_secret = encrypt_value(secret_vault, oidc_provider.client_secret)
        agent_result = await session.execute(select(Agent).order_by(Agent.created_at.asc()))
        seen_slugs: set[str] = set()
        for agent in agent_result.scalars().all():
            resolved_friendly, resolved_name, resolved_slug = derive_agent_identity(
                friendly_name=agent.friendly_name,
                name=agent.name,
                slug=agent.slug,
            )
            if agent.workspace_path:
                workspace_path = Path(agent.workspace_path)
                if not workspace_path.is_absolute():
                    agent.workspace_path = str((settings.workspaces_root.parent / workspace_path).resolve())
            candidate_slug = resolved_slug
            suffix = 2
            while candidate_slug in seen_slugs:
                candidate_slug = f"{resolved_slug}-{suffix}"
                suffix += 1
            seen_slugs.add(candidate_slug)
            agent.friendly_name = resolved_friendly
            agent.name = resolved_name
            agent.slug = candidate_slug
            normalized_provider = normalize_runtime_provider(agent.provider)
            if normalized_provider != agent.provider:
                if not (agent.base_url or "").strip():
                    definition = await session.get(ProviderDefinition, agent.provider)
                    if definition is not None and definition.base_url:
                        agent.base_url = definition.base_url.strip()
                agent.provider = normalized_provider
            agent.runtime_profile = normalize_runtime_profile_slug(agent.runtime_profile)
            if secret_vault and agent.auxiliary_models:
                migrated_aux, aux_changed = migrate_auxiliary_models(agent.auxiliary_models, secret_vault)
                if aux_changed:
                    agent.auxiliary_models = migrated_aux

            # ── Inherit new standard toolsets ──────────────────────────
            # Any toolset added to STANDARD_ENABLED_TOOLSETS is automatically
            # inherited on upgrade by the agents whose profile follows the
            # standard set. This is additive only — it never removes toolsets
            # an agent already has, and respects any toolsets the agent has
            # explicitly disabled.
            heredados = toolsets_heredados(agent.runtime_profile, agent.enabled_toolsets, agent.disabled_toolsets)
            if heredados != list(agent.enabled_toolsets or []):
                agent.enabled_toolsets = heredados
            faltantes = missing_standard_skills(agent.enabled_toolsets, agent.skills)
            if faltantes:
                agent.skills = [*(agent.skills or []), *faltantes]
            for campo, valor in teams_for_mail_agents(
                agent.integration_configs, agent.enabled_toolsets, agent.disabled_toolsets, agent.skills
            ).items():
                setattr(agent, campo, valor)
        await session.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_database()
    if not settings.fernet_key:
        logger.warning(
            "⚠️ FERNET_KEY not set — SecretVault is using jwt_secret as fallback. "
            'Generate a key with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
        )
    app.state.secret_vault = build_vault_from_settings(settings)
    await bootstrap_defaults(app.state.secret_vault)
    app.state.event_broker = EventBroker()
    app.state.workspace_manager = WorkspaceManager(settings.workspaces_root)
    try:
        async with AsyncSessionLocal() as session:
            result = await session.execute(select(Agent.id))
            live_ids = set(result.scalars())
        reclaimed = app.state.workspace_manager.cleanup_orphan_pi_configs(live_ids)
        if reclaimed:
            logger.info("Reclaimed %d orphan Pi config dirs: %s", len(reclaimed), ", ".join(reclaimed))
    except Exception:
        logger.warning("Pi config orphan sweep failed", exc_info=True)
    app.state.permission_enforcer = PermissionEnforcer(AsyncSessionLocal)
    app.state.hermes_version_manager = HermesVersionManager(AsyncSessionLocal)
    await app.state.hermes_version_manager.ensure_default_catalog_entries()
    app.state.instance_backup_service = InstanceBackupService(AsyncSessionLocal)
    app.state.installation_manager = HermesInstallationManager(
        AsyncSessionLocal,
        app.state.secret_vault,
        app.state.hermes_version_manager,
    )
    app.state.runtime_runner_client = None
    if settings.runtime_isolation_mode == "required":
        app.state.runtime_runner_client = RuntimeRunnerClient(
            settings.runtime_runner_url,
            settings.runtime_runner_token,
        )
        if not await app.state.runtime_runner_client.health():
            await app.state.runtime_runner_client.close()
            raise RuntimeError("Required isolated runtime runner is unavailable")
    app.state.runtime = HermesRuntime(
        AsyncSessionLocal,
        app.state.secret_vault,
        app.state.installation_manager,
        app.state.runtime_runner_client,
    )
    app.state.supervisor = AgentSupervisor(
        AsyncSessionLocal,
        app.state.event_broker,
        app.state.runtime,
        app.state.secret_vault,
    )
    app.state.gateway_supervisor = GatewaySupervisor(
        AsyncSessionLocal,
        app.state.event_broker,
        app.state.installation_manager,
        app.state.runtime_runner_client,
    )
    app.state.enterprise_gateways = EnterpriseGatewayManager(
        AsyncSessionLocal,
        app.state.supervisor,
        app.state.event_broker,
        app.state.secret_vault,
    )
    app.state.gateway_supervisor.set_enterprise_gateways(app.state.enterprise_gateways)
    app.state.desktop_gateway_service = DesktopGatewayService(
        AsyncSessionLocal,
        app.state.installation_manager,
    )
    await app.state.desktop_gateway_service.start()
    app.state.enrollment_service = EnrollmentService(
        AsyncSessionLocal, app.state.permission_enforcer, app.state.secret_vault
    )
    from hermeshq.services.cloud.broker import CloudBrokerService

    app.state.cloud_broker = CloudBrokerService(app.state.secret_vault, AsyncSessionLocal)
    # Expose individual gateway maps for webhook routing
    app.state.session_factory = AsyncSessionLocal
    app.state.google_chat_gateways = app.state.enterprise_gateways.google_chat_gateways
    app.state.kapso_gateways = app.state.enterprise_gateways.kapso_gateways
    app.state.comms_router = CommsRouter(AsyncSessionLocal, app.state.event_broker)

    async def log_terminal_activity(agent_id: str, event_type: str, message: str, details: dict) -> None:
        async with AsyncSessionLocal() as session:
            agent = await session.get(Agent, agent_id)
            if not agent:
                return
            agent.last_activity = datetime.now(UTC)
            session_id = str(details.get("session_id") or "").strip()
            terminal_session = None
            if session_id:
                terminal_session = await session.get(TerminalSession, session_id)
                if event_type == "terminal.session.started":
                    terminal_session = terminal_session or TerminalSession(
                        id=session_id,
                        agent_id=agent_id,
                        node_id=agent.node_id,
                        mode=str(details.get("mode") or "hybrid"),
                        cwd=str(details.get("cwd") or ""),
                        command_json=list(details.get("command") or []),
                        status="open",
                        started_at=datetime.now(UTC),
                    )
                    session.add(terminal_session)
                elif terminal_session:
                    terminal_session.updated_at = datetime.now(UTC)
            if terminal_session:
                if event_type == "terminal.input":
                    terminal_session.input_transcript += f"{message}\n"
                    terminal_session.transcript_text += f"> {message}\n"
                elif event_type == "terminal.output":
                    terminal_session.output_transcript += f"{message}\n"
                    terminal_session.transcript_text += f"< {message}\n"
                elif event_type == "terminal.session.closed":
                    terminal_session.status = "closed"
                    terminal_session.ended_at = datetime.now(UTC)
                    exit_code = details.get("exit_code")
                    terminal_session.exit_code = int(exit_code) if isinstance(exit_code, int) else None
            session.add(
                ActivityLog(
                    agent_id=agent_id,
                    node_id=agent.node_id,
                    event_type=event_type,
                    severity="info",
                    message=message,
                    details=details,
                )
            )
            await session.commit()
        await app.state.event_broker.publish(
            {
                "type": "activity.created",
                "agent_id": agent_id,
                "event_type": event_type,
                "message": message,
            },
            audience=EventAudience.for_agent(agent_id),
        )

    app.state.pty_manager = PTYManager(settings.pty_shell, audit_callback=log_terminal_activity)
    app.state.supervisor.pty_manager = app.state.pty_manager
    app.state.supervisor.gateway_supervisor = app.state.gateway_supervisor

    pi_available = app.state.runtime_runner_client is not None or shutil.which("node") is not None
    if pi_available:
        from hermeshq.services.pi_runtime import PiRuntime

        app.state.pi_runtime = PiRuntime(
            AsyncSessionLocal,
            app.state.secret_vault,
            app.state.workspace_manager,
            app.state.runtime_runner_client,
        )
        app.state.supervisor.register_runtime("pi", app.state.pi_runtime)
        logger.info("Pi runtime registered")
    else:
        logger.warning("Node.js not found — Pi runtime unavailable")
    app.state.scheduler = SchedulerService(AsyncSessionLocal, app.state.supervisor.submit_task)
    await app.state.supervisor.bootstrap_runtime()
    await app.state.scheduler.start()
    app.state.board_emisor = board_assigner.creador_de_emisor(app.state.event_broker, AsyncSessionLocal)
    app.state.board_assigner = board_assigner.crear_asignador(
        AsyncSessionLocal,
        app.state.board_emisor,
        app.state.supervisor,
        interval_seconds=settings.board_assign_interval_seconds,
        max_attempts=settings.board_max_attempts,
        max_per_tick=settings.board_max_assignments_per_tick,
    )
    app.state.board_assigner.start()
    app.state.gateway_bootstrap_task = asyncio.create_task(app.state.gateway_supervisor.bootstrap_gateways())
    app.state.enterprise_bootstrap_task = asyncio.create_task(app.state.enterprise_gateways.bootstrap())
    if app.state.runtime_runner_client is not None:

        async def _push_egress_allowlist() -> None:
            with contextlib.suppress(Exception):
                async with AsyncSessionLocal() as session:
                    await push_allowlist_to_runner(app.state.runtime_runner_client, session)

        app.state.egress_allowlist_task = asyncio.create_task(_push_egress_allowlist())

    app.state.public_chat_service = PublicChatService(
        session_factory=AsyncSessionLocal,
        event_broker=app.state.event_broker,
        supervisor=app.state.supervisor,
        secret_vault=app.state.secret_vault,
    )
    await app.state.public_chat_service.start_purge_loop()

    async def _periodic_cleanup() -> None:
        from hermeshq.routers.mcp_server import _analytics, _rate_limiter
        from hermeshq.services import ejecucion_aprobada
        from hermeshq.services.ssh_relay import reconcile_ssh_relays

        while True:
            await asyncio.sleep(60)
            _rate_limiter.cleanup()
            _analytics.evict_stale()
            if app.state.runtime_runner_client is not None:
                with contextlib.suppress(Exception):
                    async with AsyncSessionLocal() as session:
                        await reconcile_ssh_relays(app, session)
                try:
                    client = app.state.runtime_runner_client
                    async with AsyncSessionLocal() as session:
                        if set(await client.read_egress_allowlist()) != set(await effective_allowlist(session)):
                            await push_allowlist_to_runner(client, session)
                except Exception:
                    logger.warning("Egress reconciliation pending")
            try:
                await ejecucion_aprobada.barrido(AsyncSessionLocal)
            except Exception:  # noqa: BLE001
                logger.exception("barrido de aprobaciones fallido")

    app.state._cleanup_task = asyncio.create_task(_periodic_cleanup())
    mobile_notifications = asyncio.create_task(push_loop(AsyncSessionLocal))

    yield

    app.state._cleanup_task.cancel()
    mobile_notifications.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await mobile_notifications
    with contextlib.suppress(asyncio.CancelledError):
        await app.state._cleanup_task
    await app.state.board_assigner.stop()
    await app.state.public_chat_service.stop_purge_loop()
    gateway_bootstrap_task = getattr(app.state, "gateway_bootstrap_task", None)
    if gateway_bootstrap_task:
        gateway_bootstrap_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await gateway_bootstrap_task
    enterprise_bootstrap_task = getattr(app.state, "enterprise_bootstrap_task", None)
    if enterprise_bootstrap_task:
        enterprise_bootstrap_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await enterprise_bootstrap_task
    await app.state.scheduler.stop()
    await app.state.desktop_gateway_service.shutdown()
    await app.state.supervisor.shutdown_runtime()
    await app.state.gateway_supervisor.shutdown()
    await app.state.enterprise_gateways.shutdown()
    if app.state.runtime_runner_client is not None:
        app.state.egress_allowlist_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await app.state.egress_allowlist_task
        await app.state.runtime_runner_client.close()


app = FastAPI(title=settings.app_name, lifespan=lifespan)

# Request logging middleware (added first = executes last, so it logs the final response)
from hermeshq.core.request_logging import RequestLoggingMiddleware
from hermeshq.core.structured_errors import StructuredErrorMiddleware

app.add_middleware(StructuredErrorMiddleware)
app.add_middleware(RequestLoggingMiddleware)
app.add_middleware(CSRFMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Requested-With", "X-CSRF-Token", "Accept", "Origin"],
)

app.add_middleware(PublicChatCORSMiddleware)

app.include_router(auth.router, prefix=settings.api_prefix)
app.include_router(nodes.router, prefix=settings.api_prefix)
app.include_router(providers.router, prefix=settings.api_prefix)
app.include_router(hermes_versions.router, prefix=settings.api_prefix)
app.include_router(runtime_profiles.router, prefix=settings.api_prefix)
app.include_router(integration_factory.router, prefix=settings.api_prefix)
app.include_router(integration_packages.router, prefix=settings.api_prefix)
app.include_router(managed_integrations.router, prefix=settings.api_prefix)
app.include_router(mcp_access.router, prefix=settings.api_prefix)
app.include_router(agents.router, prefix=settings.api_prefix)
app.include_router(tasks.router, prefix=settings.api_prefix)
app.include_router(mobile.router, prefix=settings.api_prefix)
app.include_router(aprobaciones.user_router, prefix=settings.api_prefix)
app.include_router(aprobaciones.internal_router, prefix=settings.api_prefix)
app.include_router(aprobaciones.public_router)
app.include_router(aprobaciones.admin_router, prefix=settings.api_prefix)
app.include_router(runtime_ledger.router, prefix=settings.api_prefix)
app.include_router(dashboard.router, prefix=settings.api_prefix)
app.include_router(comms.router, prefix=settings.api_prefix)
app.include_router(internal_agents.router, prefix=settings.api_prefix)
app.include_router(internal_control.router, prefix=settings.api_prefix)
app.include_router(ssh_destinations_router, prefix=settings.api_prefix)
app.include_router(cloud_router, prefix=settings.api_prefix)
from hermeshq.routers import m365_broker as _m365_broker  # noqa: E402

app.include_router(_m365_broker.router, prefix=settings.api_prefix)
app.include_router(secrets.router, prefix=settings.api_prefix)
app.include_router(settings_router.router, prefix=settings.api_prefix)
app.include_router(backup.router, prefix=settings.api_prefix)
app.include_router(skills.router, prefix=settings.api_prefix)
app.include_router(messaging_channels.router, prefix=settings.api_prefix)
app.include_router(templates.router, prefix=settings.api_prefix)
app.include_router(logs.router, prefix=settings.api_prefix)
app.include_router(terminal_sessions.router, prefix=settings.api_prefix)
app.include_router(scheduled_tasks.router, prefix=settings.api_prefix)
app.include_router(capability_requests.router, prefix=settings.api_prefix)
app.include_router(oidc_admin.router, prefix=settings.api_prefix)
app.include_router(users.router, prefix=settings.api_prefix)
app.include_router(permission_policies.router, prefix=settings.api_prefix)
app.include_router(bot_channels_router, prefix=settings.api_prefix)
app.include_router(channel_identities_router, prefix=settings.api_prefix)
app.include_router(board_router, prefix=settings.api_prefix)
app.include_router(board_internal_router, prefix=settings.api_prefix)
app.include_router(board_control_router, prefix=settings.api_prefix)
app.include_router(audit.router, prefix=settings.api_prefix)
app.include_router(mcp_server.router)
app.include_router(desktop_gateway.router)
app.include_router(enrollment.router, prefix=settings.api_prefix)
app.include_router(webhooks.router)
app.include_router(attachments.router, prefix=settings.api_prefix)
app.include_router(m365.router, prefix=settings.api_prefix)
app.include_router(voice.router, prefix=settings.api_prefix)
app.include_router(agent_builder.router, prefix=settings.api_prefix)
app.include_router(public_chat_router)
app.include_router(public_chat_management_router, prefix=settings.api_prefix)
app.include_router(public_chat_test_router, prefix=settings.api_prefix)
app.include_router(public_chat_widget_router)

try:
    from prometheus_fastapi_instrumentator import Instrumentator

    Instrumentator(
        should_group_status_codes=True,
        should_ignore_untemplated=True,
        should_respect_env_var=False,
        excluded_handlers=["/health", "/metrics"],
    ).instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)
except ImportError:
    logger.info("prometheus-fastapi-instrumentator not installed — /metrics disabled")


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    db_ok = True
    try:
        async with AsyncSessionLocal() as session:
            await session.execute(select(1))
    except Exception:
        db_ok = False
    return HealthResponse(
        status="ok" if db_ok else "degraded",
        timestamp=datetime.now(UTC),
        version=get_app_version(),
    )


@app.websocket("/ws/stream")
async def stream(websocket: WebSocket) -> None:
    broker: EventBroker = app.state.event_broker

    token: str | None = websocket.cookies.get("hermeshq_token")

    if not token:
        # Accept the connection provisionally and wait for an auth message.
        await websocket.accept()
        try:
            raw = await asyncio.wait_for(websocket.receive_text(), timeout=10)
            payload = json.loads(raw)
            if payload.get("type") == "auth":
                token = payload.get("token")
        except (TimeoutError, json.JSONDecodeError, KeyError):
            await websocket.close(code=4401)
            return

    from hermeshq.core.security import decode_access_token_claims

    claims = decode_access_token_claims(token or "")
    if not claims or not claims.get("sub"):
        await websocket.close(code=4401)
        return

    user_id: str = claims["sub"]
    user_role: str = claims.get("role", "user")

    # Always validate against the DB: role/agent_ids claims embedded in the
    # token would otherwise keep granting access (up to 12h) after a user is
    # deactivated or their agent assignments are revoked.
    async with AsyncSessionLocal() as session:
        from hermeshq.core.security import get_user_by_subject

        db_user = await get_user_by_subject(session, user_id, claims.get("sub_kind"))
        if not db_user or not db_user.is_active:
            await websocket.close(code=4401)
            return
        user_role = db_user.role or "user"
        accessible_agent_ids = await get_accessible_agent_ids(session, db_user)

    # Build a lightweight user-like object for the broker subscription
    user = SimpleNamespace(id=user_id, role=user_role, is_active=True)

    # If we already accepted (message-based auth), don't accept again.
    if websocket.client_state == WebSocketState.CONNECTED:
        broker.register(
            websocket,
            is_admin=is_admin(user),
            agent_ids=set(accessible_agent_ids),
            user_id=user_id,
        )
    else:
        await broker.connect(websocket, is_admin=is_admin(user), agent_ids=accessible_agent_ids, user_id=user_id)

    # Handle pong responses for heartbeat
    try:
        while True:
            msg = await websocket.receive_text()
            try:
                data = json.loads(msg)
                if data.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
                    continue
                if data.get("type") == "pong":
                    continue
            except (json.JSONDecodeError, KeyError, TypeError):
                logger.debug("WebSocket received non-JSON message", exc_info=True)
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # noqa: BLE001  # WebSocket lifecycle — any error closes the socket
        logger.warning("WebSocket stream unexpected error: %s", exc)
    finally:
        # Single cleanup point for all exit paths
        broker.disconnect(websocket)


@app.websocket("/ws/pty/{agent_id}")
async def pty_stream(websocket: WebSocket, agent_id: str) -> None:
    mode = "hybrid"
    token: str | None = websocket.cookies.get("hermeshq_token")
    if not token:
        await websocket.accept()
        try:
            raw = await asyncio.wait_for(websocket.receive_text(), timeout=10)
            auth_payload = json.loads(raw)
            if auth_payload.get("type") == "auth":
                token = auth_payload.get("token")
        except (TimeoutError, json.JSONDecodeError, KeyError):
            token = None
        if not token:
            await websocket.close(code=4401)
            return
    async with AsyncSessionLocal() as session:
        user = await get_websocket_user(websocket, session, token)
        if not user:
            await websocket.close(code=4401)
            return
        agent = await session.get(Agent, agent_id)
        if not agent:
            await websocket.close(code=4404)
            return
        accessible_agent_ids = await get_accessible_agent_ids(session, user)
        if not is_admin(user) and agent_id not in accessible_agent_ids:
            await websocket.close(code=4403)
            return
        mode = agent.run_mode
        if mode == "headless":
            await websocket.close(code=4400, reason="Agent is headless")
            return
        if not terminal_allowed_for_profile(agent.runtime_profile):
            await websocket.close(code=4400, reason="Terminal is disabled for this runtime profile")
            return
        await app.state.installation_manager.sync_agent_installation(agent)
        cwd = str(app.state.installation_manager.resolve_workspace_path(agent.workspace_path))
        env = await app.state.installation_manager.build_process_env(agent)
        runtime_selection = await app.state.installation_manager.resolve_hermes_runtime(agent)
        command = comando_protegido(runtime_selection.hermes_bin)
    pty_session = await app.state.pty_manager.create_session(agent_id, mode, cwd, command=command, env=env)
    await app.state.pty_manager.attach(pty_session, websocket)
    try:
        while True:
            message = await websocket.receive_json()
            if message.get("type") == "input":
                try:
                    data = base64.b64decode(message.get("data", ""), validate=True)
                except (ValueError, TypeError):
                    continue
                await app.state.pty_manager.write_input(agent_id, data)
            elif message.get("type") == "resize":
                try:
                    cols = max(1, min(500, int(message.get("cols", pty_session.cols))))
                    rows = max(1, min(500, int(message.get("rows", pty_session.rows))))
                except (ValueError, TypeError):
                    continue
                await app.state.pty_manager.resize(agent_id, cols, rows)
            elif message.get("type") == "detach":
                break
    except WebSocketDisconnect:
        pass
    finally:
        await app.state.pty_manager.detach(pty_session, websocket)
        if pty_session.mode == "hybrid" and not pty_session.connections:
            await app.state.pty_manager.destroy_session(agent_id)
