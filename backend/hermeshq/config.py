import contextlib
import logging
import re
from pathlib import Path
from typing import Literal

logger = logging.getLogger(__name__)

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "HermesHQ"
    api_prefix: str = "/api"
    debug: bool = False
    auth_mode: str = "local"

    database_url: str = "postgresql+asyncpg://hermeshq:hermeshq@localhost:5432/hermeshq"
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60 * 12
    fernet_key: str | None = None
    oidc_issuer_url: str | None = None
    oidc_discovery_url: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: str | None = None
    oidc_redirect_uri: str | None = None
    oidc_scope: str = "openid profile email"
    oidc_provider_name: str = "OIDC Provider"
    oidc_provider_slug: str = "generic"
    oidc_post_logout_redirect_uri: str | None = None
    oidc_auto_provision_users: bool = False
    oidc_visible_providers: str = ""
    oidc_provider_login_url_google: str | None = None
    oidc_provider_login_url_microsoft: str | None = None

    resend_api_key: str | None = None
    expo_push_access_token: str = Field(default="", repr=False, exclude=True)
    from_email: str | None = None
    from_name: str | None = None
    public_base_url: str | None = None
    password_reset_token_minutes: int = 15

    admin_username: str = "admin"
    admin_password: str = ""
    admin_display_name: str = "Hermes Operator"

    workspaces_root: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[2] / "workspaces")
    branding_root: Path | None = None
    hermes_skins_root: Path | None = None
    agent_assets_root: Path | None = None
    user_assets_root: Path | None = None
    integration_packages_root: Path | None = None
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:3420"]
    cookie_secure: bool = False
    pty_shell: str = "/bin/sh"
    internal_api_base_url: str = "http://127.0.0.1:8000/api/internal"
    enrollment_public_api_url: str = ""
    # Max concurrent agent task executions.
    # Each isolated runtime is limited independently by Docker in production.
    concurrency_semaphore: int = 8
    concurrency_interactive_reserve: int = 0
    concurrency_background_max: int = 0
    concurrency_aging_seconds: int = 300
    task_parallel_lanes: bool = True
    # Max wall-clock seconds a single task execution may run.
    task_timeout_seconds: int = 3600
    task_queue_poll_seconds: float = Field(default=1.0, gt=0, le=60)
    board_max_attempts: int = Field(default=3, ge=1, le=10)
    board_assign_interval_seconds: float = Field(default=2.0, gt=0, le=60)
    board_max_assignments_per_tick: int = Field(default=4, ge=1, le=100)
    task_lease_seconds: int = Field(default=45, ge=15, le=600)
    task_heartbeat_seconds: int = Field(default=10, ge=5, le=300)
    task_max_attempts: int = Field(default=3, ge=1, le=20)
    agent_service_token_days: int = Field(default=30, gt=0)
    runtime_isolation_mode: Literal["required", "subprocess"] = "subprocess"
    runtime_runner_url: str = "http://runtime-runner:8080"
    runtime_runner_token: str = ""
    runtime_egress_allowlist: str = ""
    task_idle_timeout_seconds: int = 600
    workspace_isolation: bool = True
    agent_memory_char_limit: int = 3000
    user_memory_char_limit: int = 1800
    background_job_timeout_seconds: int = 3600
    scheduled_tasks_thinking: str = "off"
    conversation_history_max_age_hours: int = 3
    conversation_history_turn_max_chars: int = 4000
    public_chat_queue_timeout_seconds: int = 240
    public_chat_task_timeout_seconds: int = 540
    model_call_timeout_seconds: int = 120
    model_context_length: int = 0
    enrollment_llm_proxy: bool = True
    execution_lease_ttl_seconds: int = 120
    execution_lease_renew_interval_seconds: int = 30
    runner_heartbeat_interval_seconds: int = 10
    runner_heartbeat_stale_seconds: int = 60
    runner_reserva_enabled: bool = False
    runner_reserva_ttl_seconds: int = 300
    runner_reserva_max: int = 4
    execution_reconcile_interval_seconds: int = 60
    execution_reconcile_grace_seconds: int = 120
    scheduler_misfire_grace_seconds: int = 3600
    approval_central_enabled: bool = False
    approval_central_enforced: bool = False
    approval_policy_default: str = ""
    m365_agent_token_enabled: bool = False
    m365_politica_compatibilidad: bool = True
    tool_exposure_progressive_agents: str = ""
    agent_token_mode: str = "dual"
    approval_reconcile_wait_seconds: int = 1800
    accion_narrada_guard: bool = True
    runaway_guard_enabled: bool = True
    runaway_guard_max_chars: int = 120000
    runaway_guard_max_seconds: int = 900
    runaway_guard_max_compactions: int = 25
    cross_user_delegation_mode: str = "bloquear"
    cross_user_delegation_exceptions: list[dict] = []
    public_chat_total_budget_seconds: int = 570
    public_chat_user_messages_per_minute: int = 20
    public_chat_user_sessions_per_minute: int = 5
    public_chat_bot_messages_per_minute: int = 600
    public_chat_bot_sessions_per_minute: int = 150
    public_chat_session_messages_per_minute: int = 10
    public_chat_ip_messages_per_minute: int = 20
    public_chat_ip_sessions_per_minute: int = 5
    public_chat_ip_auth_failures_per_minute: int = 20
    public_chat_trusted_proxies: list[str] = [
        "127.0.0.0/8",
        "::1/128",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
    ]
    compression_threshold: float = 0.75
    compression_target_ratio: float = 0.50

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    def model_post_init(self, __context) -> None:
        if self.jwt_secret == "":
            if not self.debug:
                raise RuntimeError(
                    "JWT_SECRET is not set. Set a persistent JWT_SECRET before running in production, "
                    "or set DEBUG=true for development."
                )
            import secrets as _secrets

            self.jwt_secret = _secrets.token_urlsafe(32)
            # Persist the generated secret so it survives container restarts.
            # Without this, the SecretVault (which uses jwt_secret as Fernet seed
            # when FERNET_KEY is unset) would be unable to decrypt stored secrets
            # after every restart.
            configured_env = self.model_config.get("env_file")
            if isinstance(configured_env, (str, Path)):
                env_path = Path(configured_env)
            elif configured_env:
                env_path = Path(configured_env[0])
            else:
                env_path = Path(".env")
            if not env_path.is_absolute():
                env_path = Path(__file__).resolve().parents[1] / env_path
            try:
                lines = env_path.read_text().splitlines() if env_path.exists() else []
                found = False
                new_lines: list[str] = []
                for line in lines:
                    if line.strip().startswith("JWT_SECRET="):
                        new_lines.append(f"JWT_SECRET={self.jwt_secret}")
                        found = True
                    else:
                        new_lines.append(line)
                if not found:
                    new_lines.append(f"JWT_SECRET={self.jwt_secret}")
                env_path.write_text("\n".join(new_lines) + "\n")
                import os as _os

                with contextlib.suppress(OSError):
                    _os.chmod(env_path, 0o600)
                logger.warning(
                    "⚠️ JWT_SECRET was empty — auto-generated and saved to %s. "
                    "Set JWT_SECRET in your environment for production.",
                    env_path,
                )
            except OSError:
                if not self.debug:
                    raise RuntimeError(
                        "JWT_SECRET is not set and could not be persisted to "
                        f"{env_path}. Set JWT_SECRET in your environment before "
                        "running in production, or set DEBUG=true to bypass."
                    )
                logger.warning(
                    "⚠️ JWT_SECRET was empty — auto-generated but could NOT persist to %s. "
                    "Secrets will break on next restart!",
                    env_path,
                )
        elif self.jwt_secret in ("change-me", "changeme", "secret") or len(self.jwt_secret) < 16:
            if not self.debug:
                raise RuntimeError(
                    f"JWT_SECRET is using a weak or default value ('{self.jwt_secret[:8]}...'). "
                    "Set a secure JWT_SECRET (min 16 chars) before running in production, "
                    "or set DEBUG=true to bypass this check."
                )
            logger.warning(
                "⚠️ JWT_SECRET is using default value 'change-me'. "
                "This is insecure for production. To rotate, set FERNET_KEY first "
                "and then use the rotate-secrets CLI command."
            )
        if not self.fernet_key:
            if not self.debug:
                raise RuntimeError(
                    "FERNET_KEY is not set. Set an independent, persistent FERNET_KEY "
                    "before running in production, or set DEBUG=true for development."
                )
            logger.warning("⚠️ FERNET_KEY is not set; JWT_SECRET will be used for development-only encryption.")
        if self.admin_password in ("", "admin123") or len(self.admin_password) < 12:
            if not self.debug:
                raise RuntimeError(
                    "ADMIN_PASSWORD is empty, too short, or uses the default value. "
                    "Set a secure ADMIN_PASSWORD before running in production, "
                    "or set DEBUG=true to bypass this check."
                )
            logger.warning("⚠️ ADMIN_PASSWORD is not set or using default value. This is insecure for production!")
        if not self.debug and self.runtime_isolation_mode != "required":
            raise RuntimeError("RUNTIME_ISOLATION_MODE=required is mandatory outside DEBUG mode")
        if self.runtime_isolation_mode == "required" and not re.fullmatch(
            r"[A-Za-z0-9_-]{32,256}", self.runtime_runner_token
        ):
            raise RuntimeError("RUNTIME_RUNNER_TOKEN must be a 32-256 character URL-safe token")
        if not self.debug and not self.cookie_secure:
            raise RuntimeError("COOKIE_SECURE=true is mandatory outside DEBUG mode")
        if self.task_heartbeat_seconds * 2 >= self.task_lease_seconds:
            raise RuntimeError("TASK_HEARTBEAT_SECONDS must be less than half of TASK_LEASE_SECONDS")
        self.workspaces_root = self.workspaces_root.resolve()
        if self.branding_root is None:
            self.branding_root = self.workspaces_root / "_branding"
        if self.hermes_skins_root is None:
            self.hermes_skins_root = self.workspaces_root / "_hermes_skins"
        if self.agent_assets_root is None:
            self.agent_assets_root = self.workspaces_root / "_agent_assets"
        if self.user_assets_root is None:
            self.user_assets_root = self.workspaces_root / "_user_assets"
        if self.integration_packages_root is None:
            self.integration_packages_root = self.workspaces_root / "_integration_packages"
        self.branding_root = self.branding_root.resolve()
        self.hermes_skins_root = self.hermes_skins_root.resolve()
        self.agent_assets_root = self.agent_assets_root.resolve()
        self.user_assets_root = self.user_assets_root.resolve()
        self.integration_packages_root = self.integration_packages_root.resolve()


_settings_instance: Settings | None = None


def get_settings() -> Settings:
    global _settings_instance
    if _settings_instance is None:
        _settings_instance = Settings()
    return _settings_instance


RUNTIME_MUTABLE_SETTINGS = frozenset({"concurrency_semaphore"})


def update_runtime_setting(key: str, value: object) -> None:
    """Update a setting value at runtime without restart (allowlisted keys only)."""
    if key not in RUNTIME_MUTABLE_SETTINGS:
        raise ValueError(f"Setting '{key}' cannot be changed at runtime")
    global _settings_instance
    s = get_settings()
    setattr(s, key, value)
