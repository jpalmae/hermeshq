from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import shutil
import socket
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from sqlalchemy import delete, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from hermeshq.config import get_settings
from hermeshq.models.activity import ActivityLog
from hermeshq.models.agent import Agent
from hermeshq.models.agent_assignment import AgentAssignment
from hermeshq.models.app_settings import AppSettings
from hermeshq.models.board import BoardChannel, BoardChannelAgent, BoardChannelUser, BoardPost, BoardTask, BoardTaskDep
from hermeshq.models.bot_channel import BotChannel, PublicChatDeliveryPref, UserChannelIdentity
from hermeshq.models.conversation_thread import ConversationThread
from hermeshq.models.hermes_version import HermesVersion
from hermeshq.models.integration_draft import IntegrationDraft
from hermeshq.models.message import AgentMessage
from hermeshq.models.messaging_channel import MessagingChannel
from hermeshq.models.node import Node
from hermeshq.models.permission_policy import PermissionPolicy
from hermeshq.models.provider import ProviderDefinition
from hermeshq.models.public_chat import PublicChatApiKey
from hermeshq.models.scheduled_task import ScheduledTask
from hermeshq.models.secret import Secret
from hermeshq.models.task import Task
from hermeshq.models.template import AgentTemplate
from hermeshq.models.terminal_session import TerminalSession
from hermeshq.models.user import User
from hermeshq.schemas.backup import (
    InstanceBackupCreateRequest,
    InstanceBackupRestoreJobRead,
    InstanceBackupRestoreRead,
    InstanceBackupSummary,
    InstanceBackupValidationRead,
)
from hermeshq.services.policy_store import policy_ids
from hermeshq.versioning import get_app_version

LEGACY_SCHEMA_VERSION = "2026.04.28.1"
BACKUP_SCHEMA_VERSION = "2026.12.13.1"
ENCRYPTED_SECRETS_PATH = "secrets/secrets.enc.json"

# Maximum allowed sizes for backup archives to prevent zip bombs.
MAX_ARCHIVE_TOTAL_UNCOMPRESSED_SIZE = 2 * 1024 * 1024 * 1024  # 2 GB
MAX_ARCHIVE_SINGLE_FILE_SIZE = 500 * 1024 * 1024  # 500 MB


class InstanceBackupError(RuntimeError):
    pass


@dataclass
class RestorePayload:
    summary: InstanceBackupSummary
    database: dict[str, list[dict[str, Any]]]
    secret_rows: list[dict[str, Any]]
    extracted_root: Path
    workspace_map: dict[str, dict[str, str]]


@dataclass
class RestoreJobState:
    id: str
    mode: str
    status: str = "queued"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    completed_at: datetime | None = None
    current_step: str | None = None
    summary: InstanceBackupSummary | None = None
    restored_counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


class InstanceBackupService:
    ADDED_TABLES: tuple[tuple[str, type], ...] = (
        ("bot_channels", BotChannel),
        ("user_channel_identities", UserChannelIdentity),
        ("public_chat_api_keys", PublicChatApiKey),
        ("public_chat_delivery_prefs", PublicChatDeliveryPref),
        ("board_channels", BoardChannel),
        ("board_channel_agents", BoardChannelAgent),
        ("board_channel_users", BoardChannelUser),
        ("board_tasks", BoardTask),
        ("board_task_deps", BoardTaskDep),
        ("board_posts", BoardPost),
    )
    CORE_TABLES: tuple[tuple[str, type], ...] = (
        ("app_settings", AppSettings),
        ("nodes", Node),
        ("providers", ProviderDefinition),
        ("hermes_versions", HermesVersion),
        ("users", User),
        ("secrets", Secret),
        ("permission_policies", PermissionPolicy),
        ("agents", Agent),
        *ADDED_TABLES,
        ("agent_assignments", AgentAssignment),
        ("messaging_channels", MessagingChannel),
        ("scheduled_tasks", ScheduledTask),
        ("agent_templates", AgentTemplate),
        ("integration_drafts", IntegrationDraft),
    )
    OPTIONAL_TABLES: tuple[tuple[str, type, str], ...] = (
        ("tasks", Task, "include_task_history"),
        ("conversation_threads", ConversationThread, "include_task_history"),
        ("agent_messages", AgentMessage, "include_task_history"),
        ("activity_logs", ActivityLog, "include_activity_logs"),
        ("terminal_sessions", TerminalSession, "include_terminal_sessions"),
    )

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self.session_factory = session_factory
        self.settings = get_settings()
        self._restore_jobs: dict[str, RestoreJobState] = {}
        self._restore_lock = asyncio.Lock()

    async def create_backup_archive(
        self, payload: InstanceBackupCreateRequest
    ) -> tuple[Path, str, InstanceBackupSummary]:
        if not payload.passphrase.strip():
            raise InstanceBackupError("Backup passphrase is required")

        archive_dir = self.settings.workspaces_root / "_backups"
        archive_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = Path(
            tempfile.NamedTemporaryFile(
                prefix="hermeshq-backup-",
                suffix=".zip",
                dir=archive_dir,
                delete=False,
            ).name
        )

        try:
            async with self.session_factory() as session:
                await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
                database_payload = await self._collect_database_rows(session, payload)
                secret_rows = await self._collect_secret_rows(session)
            workspace_map = self._build_workspace_map(database_payload["agents"])
            summary = self._build_summary(database_payload, payload, workspace_map)
            self._check_database(database_payload, summary)
            self._workspace_map(self._manifest_payload(summary, workspace_map), summary)
            with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                self._write_json(
                    archive,
                    "manifest.json",
                    self._manifest_payload(summary, workspace_map),
                )
                for table_name, rows in database_payload.items():
                    self._write_json(archive, f"database/{table_name}.json", rows)
                encrypted_secrets = self._encrypt_payload({"secrets": secret_rows}, payload.passphrase)
                self._write_json(archive, ENCRYPTED_SECRETS_PATH, encrypted_secrets)
                self._zip_directory(archive, self.settings.branding_root, "files/branding")
                self._zip_directory(archive, self.settings.hermes_skins_root, "files/hermes_skins")
                self._zip_directory(archive, self.settings.agent_assets_root, "files/agent_assets")
                self._zip_directory(archive, self.settings.user_assets_root, "files/user_assets")
                self._zip_directory(archive, self.settings.integration_packages_root, "files/integration_packages")
                self._zip_directory(
                    archive,
                    self.settings.workspaces_root / "_integration_factory",
                    "files/integration_factory",
                )
                for _agent_id, item in workspace_map.items():
                    source = Path(item["source_path"])
                    target = f"files/workspaces/{item['archive_dir']}"
                    exclude = (
                        []
                        if payload.include_messaging_sessions
                        else [
                            ".hermes/sessions",
                            ".hermes/whatsapp/session",
                        ]
                    )
                    self._zip_directory(archive, source, target, exclude_prefixes=exclude)
                errors = self._validate_archive_members(archive, summary)
                if errors:
                    raise InstanceBackupError("; ".join(errors))
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise

        filename = f"hermeshq-backup-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}.zip"
        return tmp_path, filename, summary

    async def validate_backup_archive(
        self, archive_path: Path, passphrase: str | None = None
    ) -> InstanceBackupValidationRead:
        try:
            with zipfile.ZipFile(archive_path, "r") as archive:
                manifest = self._read_json(archive, "manifest.json")
                summary = self._summary_from_manifest(manifest)
                errors = self._validate_archive_members(archive, summary)
                if not errors:
                    self._check_database(self._read_database(archive, summary), summary)
                    self._workspace_map(manifest, summary)
                decrypted_sections: list[str] = []
                if passphrase and not errors:
                    encrypted_secrets = self._read_json(archive, ENCRYPTED_SECRETS_PATH)
                    self._decrypt_payload(encrypted_secrets, passphrase)
                    decrypted_sections.append("secrets")
                return InstanceBackupValidationRead(
                    valid=not errors,
                    filename=archive_path.name,
                    summary=summary,
                    decrypted_sections=decrypted_sections,
                    errors=errors,
                )
        except InvalidToken:
            return InstanceBackupValidationRead(
                valid=False,
                filename=archive_path.name,
                errors=["Backup passphrase could not decrypt the encrypted sections."],
            )
        except Exception as exc:  # noqa: BLE001  # backup validation — surface any decrypt error
            return InstanceBackupValidationRead(
                valid=False,
                filename=archive_path.name,
                errors=[str(exc)],
            )

    async def restore_backup_archive(
        self, archive_path: Path, passphrase: str, mode: str, app_state
    ) -> InstanceBackupRestoreRead:
        if mode not in {"replace", "merge"}:
            raise InstanceBackupError("Restore mode must be 'replace' or 'merge'")
        async with self._restore_lock:
            payload = await self._load_restore_payload(archive_path, passphrase)
            try:
                restored_counts = await self._apply_restore(payload, mode)
                warnings = await self._post_restore_sync(app_state)
                return InstanceBackupRestoreRead(
                    restored=True,
                    mode=mode,
                    summary=payload.summary,
                    restored_counts=restored_counts,
                    warnings=warnings,
                )
            finally:
                shutil.rmtree(payload.extracted_root, ignore_errors=True)

    async def _apply_restore(
        self, payload: RestorePayload, mode: str, job: RestoreJobState | None = None
    ) -> dict[str, int]:
        if mode == "replace" and payload.summary.schema_version == LEGACY_SCHEMA_VERSION:
            raise InstanceBackupError("Legacy archives can only be merged: board and policies are missing.")
        async with self.session_factory() as session:
            if job:
                job.current_step = "Restoring database"
            if mode == "replace":
                await self._clear_existing_state(session)
            counts = await self._restore_database(session, payload, mode)
            if job:
                job.current_step = "Restoring files"
            with contextlib.ExitStack() as cleanup, contextlib.ExitStack() as rollback:
                self._restore_file_roots(payload, mode, cleanup, rollback)
                await session.commit()
                rollback.pop_all()
            return counts

    async def start_restore_job(
        self,
        archive_path: Path,
        passphrase: str,
        mode: str,
        app_state,
    ) -> InstanceBackupRestoreJobRead:
        if mode not in {"replace", "merge"}:
            raise InstanceBackupError("Restore mode must be 'replace' or 'merge'")
        if any(job.status in {"queued", "running"} for job in self._restore_jobs.values()):
            raise InstanceBackupError("Another restore is already running")
        restore_dir = self.settings.workspaces_root / "_backups" / "_restore_jobs"
        restore_dir.mkdir(parents=True, exist_ok=True)
        preserved_archive = Path(
            tempfile.NamedTemporaryFile(
                prefix="hermeshq-restore-job-",
                suffix=archive_path.suffix or ".zip",
                dir=restore_dir,
                delete=False,
            ).name
        )
        shutil.copy2(archive_path, preserved_archive)
        job = RestoreJobState(id=str(uuid4()), mode=mode)
        self._restore_jobs[job.id] = job
        asyncio.create_task(self._run_restore_job(job.id, preserved_archive, passphrase, mode, app_state))
        return self._serialize_restore_job(job)

    def get_restore_job(self, job_id: str) -> InstanceBackupRestoreJobRead:
        job = self._restore_jobs.get(job_id)
        if not job:
            raise InstanceBackupError(f"Restore job '{job_id}' was not found")
        return self._serialize_restore_job(job)

    async def _run_restore_job(
        self,
        job_id: str,
        archive_path: Path,
        passphrase: str,
        mode: str,
        app_state,
    ) -> None:
        job = self._restore_jobs[job_id]
        try:
            async with self._restore_lock:
                job.status = "running"
                job.started_at = datetime.now(UTC)
                job.current_step = "Loading backup archive"
                payload = await self._load_restore_payload(archive_path, passphrase)
                job.summary = payload.summary
                try:
                    job.restored_counts = await self._apply_restore(payload, mode, job)
                    job.current_step = "Rehydrating Hermes runtimes and agents"
                    job.warnings = await self._post_restore_sync(
                        app_state,
                        progress_callback=lambda step: self._update_restore_job_step(job_id, step),
                    )
                    job.status = "succeeded"
                    job.current_step = "Restore completed"
                finally:
                    shutil.rmtree(payload.extracted_root, ignore_errors=True)
        except Exception as exc:  # noqa: BLE001  # restore — any failure marks job as failed
            job.status = "failed"
            job.error = str(exc)
            job.current_step = "Restore failed"
        finally:
            job.completed_at = datetime.now(UTC)
            with contextlib.suppress(Exception):
                archive_path.unlink(missing_ok=True)

    def _update_restore_job_step(self, job_id: str, step: str) -> None:
        job = self._restore_jobs.get(job_id)
        if job:
            job.current_step = step

    def _serialize_restore_job(self, job: RestoreJobState) -> InstanceBackupRestoreJobRead:
        return InstanceBackupRestoreJobRead(
            id=job.id,
            status=job.status,
            mode=job.mode,  # type: ignore[arg-type]
            created_at=job.created_at,
            started_at=job.started_at,
            completed_at=job.completed_at,
            current_step=job.current_step,
            summary=job.summary,
            restored_counts=job.restored_counts,
            warnings=job.warnings,
            error=job.error,
        )

    async def _collect_database_rows(
        self, session: AsyncSession, payload: InstanceBackupCreateRequest
    ) -> dict[str, list[dict[str, Any]]]:
        data: dict[str, list[dict[str, Any]]] = {}
        tables = [
            *self.CORE_TABLES,
            *((name, model) for name, model, opt in self.OPTIONAL_TABLES if getattr(payload, opt)),
        ]
        for table_name, model in tables:
            if model is not Secret:
                rows = (await session.scalars(select(model))).all()
                data[table_name] = [self._serialize_row(row) for row in rows]
        if not payload.include_task_history:
            for row in data.get("activity_logs", []):
                row["task_id"] = None
            for row in data["board_tasks"]:
                row["last_execution_task_id"] = None
        return data

    async def _collect_secret_rows(self, session: AsyncSession) -> list[dict[str, Any]]:
        vault = self._secret_vault()
        rows = (await session.scalars(select(Secret))).all()
        return [
            {
                "id": row.id,
                "name": row.name,
                "provider": row.provider,
                "created_at": row.created_at.isoformat(),
                "updated_at": row.updated_at.isoformat(),
                "value": vault.decrypt(row.value_enc),
            }
            for row in rows
        ]

    def _build_workspace_map(self, agents: list[dict]) -> dict[str, dict[str, str]]:
        mapping: dict[str, dict[str, str]] = {}
        used: set[str] = set()
        for agent in agents:
            source = Path(agent["workspace_path"])
            if not agent["workspace_path"] or not source.is_dir():
                continue
            archive_dir = source.name
            if archive_dir in used:
                base = f"{source.name}-{agent['id'][:8]}"
                archive_dir = base
                suffix = 2
                while archive_dir in used:
                    archive_dir = f"{base}-{suffix}"
                    suffix += 1
            used.add(archive_dir)
            mapping[agent["id"]] = {
                "archive_dir": archive_dir,
                "source_path": str(source),
                "restore_path": str((self.settings.workspaces_root / archive_dir).resolve()),
            }
        return mapping

    def _workspace_map(self, manifest: dict, summary: InstanceBackupSummary) -> dict[str, dict[str, str]]:
        mapping = dict(manifest.get("workspace_map") or {})
        if len(mapping) != summary.counts.get("workspaces"):
            raise InstanceBackupError("Workspace count mismatch")
        seen = set()
        for item in mapping.values():
            folder = item["archive_dir"]
            if not folder or Path(folder).name != folder or folder.startswith((".", "_")) or folder in seen:
                raise InstanceBackupError("Invalid or duplicate workspace name")
            seen.add(folder)
            item["restore_path"] = str(self.settings.workspaces_root / folder)
        return mapping

    def _build_summary(
        self,
        database_payload: dict[str, list[dict[str, Any]]],
        payload: InstanceBackupCreateRequest,
        workspace_map: dict[str, dict[str, str]],
    ) -> InstanceBackupSummary:
        included_sections = [
            "database",
            "secrets",
            "branding",
            "skins",
            "agent_assets",
            "user_assets",
            "integration_packages",
            "integration_factory",
            "workspaces",
        ]
        counts = {table: len(rows) for table, rows in database_payload.items()}
        counts["workspaces"] = len(workspace_map)
        return InstanceBackupSummary(
            schema_version=BACKUP_SCHEMA_VERSION,
            app_version=get_app_version(),
            created_at=datetime.now(UTC),
            source_hostname=socket.gethostname(),
            source_instance_root=str(self.settings.workspaces_root.parent),
            included_sections=included_sections,
            counts=counts,
            options={
                "include_activity_logs": payload.include_activity_logs,
                "include_task_history": payload.include_task_history,
                "include_terminal_sessions": payload.include_terminal_sessions,
                "include_messaging_sessions": payload.include_messaging_sessions,
            },
            warnings=[
                "Portable export: excludes external account sessions, enrolled devices, notification history, audit and pending approvals.",
                *(
                    [f"Missing workspace directories: {counts['agents'] - counts['workspaces']}"]
                    if counts["agents"] != counts["workspaces"]
                    else []
                ),
            ],
            encrypted_sections=["secrets"],
        )

    def _manifest_payload(
        self, summary: InstanceBackupSummary, workspace_map: dict[str, dict[str, str]]
    ) -> dict[str, Any]:
        return {
            "schema_version": summary.schema_version,
            "app_version": summary.app_version,
            "created_at": summary.created_at.isoformat(),
            "source_hostname": summary.source_hostname,
            "source_instance_root": summary.source_instance_root,
            "included_sections": summary.included_sections,
            "counts": summary.counts,
            "options": summary.options,
            "warnings": summary.warnings,
            "encrypted_sections": summary.encrypted_sections,
            "workspace_map": workspace_map,
        }

    def _summary_from_manifest(self, manifest: dict[str, Any]) -> InstanceBackupSummary:
        created_at = manifest.get("created_at")
        if not isinstance(created_at, str):
            raise InstanceBackupError("Backup manifest is missing created_at")
        return InstanceBackupSummary(
            schema_version=str(manifest.get("schema_version") or ""),
            app_version=str(manifest.get("app_version") or ""),
            created_at=datetime.fromisoformat(created_at),
            source_hostname=str(manifest.get("source_hostname") or ""),
            source_instance_root=str(manifest.get("source_instance_root") or ""),
            included_sections=list(manifest.get("included_sections") or []),
            counts=dict(manifest.get("counts") or {}),
            options=dict(manifest.get("options") or {}),
            warnings=list(manifest.get("warnings") or []),
            encrypted_sections=list(manifest.get("encrypted_sections") or []),
        )

    def _validate_archive_members(self, archive: zipfile.ZipFile, summary: InstanceBackupSummary) -> list[str]:
        errors: list[str] = []
        members = set(archive.namelist())
        if len(members) != len(archive.infolist()):
            errors.append("Backup contains duplicate entries.")
        required = {"manifest.json", ENCRYPTED_SECRETS_PATH}
        required.update(f"database/{name}.json" for name, _ in self._tables(summary))
        if summary.schema_version == LEGACY_SCHEMA_VERSION:
            summary.warnings.append("Legacy backup: no board, permission policies or delivery settings. Merge only.")
        if (
            any(m.file_size > MAX_ARCHIVE_SINGLE_FILE_SIZE for m in archive.infolist())
            or sum(m.file_size for m in archive.infolist()) > MAX_ARCHIVE_TOTAL_UNCOMPRESSED_SIZE
        ):
            errors.append("Backup exceeds the restore size limits.")
        for name in sorted(required):
            if name not in members:
                errors.append(f"Backup archive is missing required member '{name}'.")
        if summary.schema_version not in (BACKUP_SCHEMA_VERSION, LEGACY_SCHEMA_VERSION):
            errors.append(f"Backup schema '{summary.schema_version}' is not supported by this HermesHQ version.")
        return errors

    def _tables(self, summary: InstanceBackupSummary) -> list[tuple[str, type]]:
        legacy = summary.schema_version == LEGACY_SCHEMA_VERSION
        return [
            (name, model)
            for name, model in self.CORE_TABLES
            if model is not Secret
            and not (legacy and (model is PermissionPolicy or (name, model) in self.ADDED_TABLES))
        ] + [(name, model) for name, model, opt in self.OPTIONAL_TABLES if summary.options.get(opt)]

    def _read_database(self, archive: zipfile.ZipFile, summary: InstanceBackupSummary) -> dict[str, list[dict]]:
        return {name: self._read_json(archive, f"database/{name}.json") for name, _ in self._tables(summary)}

    def _check_database(self, database: dict[str, list[dict]], summary: InstanceBackupSummary) -> None:
        ids = {model.__tablename__: {row.get("id") for row in database[name]} for name, model in self._tables(summary)}
        for name, model in self._tables(summary):
            rows = database[name]
            if len(rows) != summary.counts.get(name):
                raise InstanceBackupError(f"Row count mismatch: {name}")
            keys = set()
            for row in rows:
                key = tuple(row.get(col.name) for col in model.__mapper__.primary_key)
                if None in key or key in keys:
                    raise InstanceBackupError(f"Missing or duplicate key: {name}")
                keys.add(key)
                if model is ActivityLog and not summary.options.get("include_task_history"):
                    row["task_id"] = None
                for fk in model.__table__.foreign_keys:
                    value = row.get(fk.parent.name)
                    if value is not None and value not in ids.get(fk.column.table.name, set()):
                        raise InstanceBackupError(
                            f"Missing reference: {name}.{fk.parent.name} → {fk.column.table.name}"
                        )
                if model in (Agent, AgentTemplate):
                    config = row if model is Agent else row.get("config")
                    if not isinstance(config, dict):
                        raise InstanceBackupError("Invalid template configuration")
                    try:
                        refs = policy_ids(config.get("permission_policy_id"), config.get("permission_policy_ids"))
                    except ValueError as exc:
                        raise InstanceBackupError("Invalid permission policy reference") from exc
                    if not set(refs).issubset(ids.get("permission_policies", set())):
                        raise InstanceBackupError("Missing chained permission policy")

    async def _load_restore_payload(self, archive_path: Path, passphrase: str) -> RestorePayload:
        extracted_root = Path(tempfile.mkdtemp(prefix="hermeshq-restore-"))
        try:
            with zipfile.ZipFile(archive_path, "r") as archive:
                total_uncompressed = 0
                for member in archive.infolist():
                    target = (extracted_root / member.filename).resolve()
                    if extracted_root.resolve() not in [target, *target.parents]:
                        raise InstanceBackupError(f"Backup archive contains an invalid path '{member.filename}'")
                    if member.file_size > MAX_ARCHIVE_SINGLE_FILE_SIZE:
                        raise InstanceBackupError(
                            f"Backup entry '{member.filename}' exceeds the single-file limit "
                            f"({MAX_ARCHIVE_SINGLE_FILE_SIZE // (1024 * 1024)} MB)"
                        )
                    total_uncompressed += member.file_size
                if total_uncompressed > MAX_ARCHIVE_TOTAL_UNCOMPRESSED_SIZE:
                    raise InstanceBackupError(
                        f"Backup archive total uncompressed size ({total_uncompressed // (1024 * 1024)} MB) "
                        f"exceeds the allowed limit ({MAX_ARCHIVE_TOTAL_UNCOMPRESSED_SIZE // (1024 * 1024 * 1024)} GB)"
                    )
                archive.extractall(extracted_root)
                manifest = json.loads((extracted_root / "manifest.json").read_text(encoding="utf-8"))
                summary = self._summary_from_manifest(manifest)
                validation = self._validate_archive_members(archive, summary)
                if validation:
                    raise InstanceBackupError("; ".join(validation))
            secret_blob = json.loads((extracted_root / ENCRYPTED_SECRETS_PATH).read_text(encoding="utf-8"))
            secrets = self._decrypt_payload(secret_blob, passphrase).get("secrets") or []
            database = {
                name: json.loads((extracted_root / "database" / f"{name}.json").read_text(encoding="utf-8"))
                for name, _ in self._tables(summary)
            }
            self._check_database(database, summary)
            workspace_map = self._workspace_map(manifest, summary)
            for agent in database["agents"]:
                target = workspace_map.get(agent["id"])
                if not target:
                    name = Path(agent["workspace_path"]).name or agent["slug"]
                    if not name or name.startswith((".", "_")) or Path(name).name != name:
                        raise InstanceBackupError("Invalid workspace name")
                    agent["workspace_path"] = str(self.settings.workspaces_root / name)
                else:
                    agent["workspace_path"] = target["restore_path"]
            return RestorePayload(
                summary=summary,
                database=database,
                secret_rows=list(secrets),
                extracted_root=extracted_root,
                workspace_map=workspace_map,
            )
        except Exception:
            shutil.rmtree(extracted_root, ignore_errors=True)
            raise

    async def _clear_existing_state(self, session: AsyncSession) -> None:
        for _, model, _ in reversed(self.OPTIONAL_TABLES):
            await session.execute(delete(model))
        for _, model in reversed(self.CORE_TABLES):
            await session.execute(delete(model))

    async def _restore_database(
        self,
        session: AsyncSession,
        payload: RestorePayload,
        mode: str,
    ) -> dict[str, int]:
        restored_counts: dict[str, int] = {}
        for table_name, model in self.CORE_TABLES:
            if model is Secret:
                continue
            rows = payload.database.get(table_name, [])
            restored_counts[table_name] = await self._upsert_rows(session, model, rows, mode)
        restored_counts["secrets"] = await self._restore_secrets(session, payload.secret_rows, mode)
        for table_name, model, option_name in self.OPTIONAL_TABLES:
            if not payload.summary.options.get(option_name):
                continue
            rows = payload.database.get(table_name, [])
            restored_counts[table_name] = await self._upsert_rows(session, model, rows, mode)
        return restored_counts

    async def _restore_secrets(self, session: AsyncSession, rows: list[dict[str, Any]], mode: str) -> int:
        vault = self._secret_vault()
        count = 0
        for row in rows:
            payload = dict(row)
            value = str(payload.pop("value", "") or "")
            payload["value_enc"] = vault.encrypt(value)
            secret = await session.get(Secret, payload["id"])
            if secret is None:
                session.add(Secret(**self._deserialize_payload(Secret, payload)))
            else:
                restored = self._deserialize_payload(Secret, payload)
                if mode == "merge":
                    # Merge: only fill in fields that are currently empty/None
                    for key, value in restored.items():
                        if getattr(secret, key, None) is None:
                            setattr(secret, key, value)
                else:
                    # Replace: overwrite all fields
                    for key, value in restored.items():
                        setattr(secret, key, value)
            count += 1
        return count

    async def _upsert_rows(self, session: AsyncSession, model: type, rows: list[dict[str, Any]], mode: str) -> int:
        pk_names = [col.name for col in model.__mapper__.primary_key]
        deferred = []
        recursive = [fk.parent.name for fk in model.__table__.foreign_keys if fk.column.table is model.__table__]
        count = 0
        for row in rows:
            payload = self._deserialize_payload(model, row)
            existing = await session.get(model, tuple(payload[name] for name in pk_names))
            if existing is None:
                obj = model(**payload)
                if model in (Agent, MessagingChannel):
                    obj.status = "stopped"
                for field_name in recursive:
                    if field_name in payload:
                        deferred.append((obj, field_name, payload[field_name]))
                        setattr(obj, field_name, None)
                session.add(obj)
            elif mode == "merge":
                if model is Agent and Path(existing.workspace_path).name != Path(payload["workspace_path"]).name:
                    raise InstanceBackupError(f"Workspace conflict for {existing.slug}")
                for key, value in payload.items():
                    if getattr(existing, key, None) is None:
                        if key in recursive:
                            deferred.append((existing, key, value))
                        else:
                            setattr(existing, key, value)
            else:
                for key, value in payload.items():
                    setattr(existing, key, value)
            count += 1
        await session.flush()
        for obj, field_name, value in deferred:
            setattr(obj, field_name, value)
        await session.flush()
        return count

    def _restore_file_roots(
        self, payload: RestorePayload, mode: str, cleanup: contextlib.ExitStack, rollback: contextlib.ExitStack
    ) -> None:
        files_root = payload.extracted_root / "files"
        roots = {
            files_root / name: getattr(self.settings, name + "_root")
            for name in ("branding", "hermes_skins", "agent_assets", "user_assets", "integration_packages")
        }
        roots[files_root / "integration_factory"] = self.settings.workspaces_root / "_integration_factory"
        for workspace in payload.workspace_map.values():
            roots[files_root / "workspaces" / workspace["archive_dir"]] = Path(workspace["restore_path"])
        for source, destination in roots.items():
            if mode == "merge":
                self._merge_directory(source, destination, rollback)
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                previous = destination.with_name(f"_previous-{uuid4()}")
                destination.rename(previous)
                rollback.callback(previous.rename, destination)
                cleanup.callback(shutil.rmtree, previous, ignore_errors=True)
            rollback.callback(shutil.rmtree, destination, ignore_errors=True)
            if source.exists():
                shutil.copytree(source, destination)
            else:
                destination.mkdir()
        if mode == "replace":
            self._retire_orphan_workspaces(set(roots.values()), cleanup, rollback)

    def _retire_orphan_workspaces(
        self, destinations: set[Path], cleanup: contextlib.ExitStack, rollback: contextlib.ExitStack
    ) -> None:
        root = self.settings.workspaces_root
        if not root.is_dir():
            return
        keep = {path for dest in destinations for path in (dest, *dest.parents)}
        for entry in root.iterdir():
            if entry.name.startswith(("_", ".")) or entry.is_symlink() or not entry.is_dir() or entry in keep:
                continue
            previous = entry.with_name(f"_previous-{uuid4()}")
            entry.rename(previous)
            rollback.callback(previous.rename, entry)
            cleanup.callback(shutil.rmtree, previous, ignore_errors=True)

    def _merge_directory(self, source: Path, destination: Path, rollback: contextlib.ExitStack) -> None:
        if not source.is_dir():
            return
        if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
            raise InstanceBackupError(f"Conflicting directory: {destination.name}")
        if not destination.exists():
            destination.mkdir(parents=True)
            rollback.callback(destination.rmdir)
        for entry in source.iterdir():
            target = destination / entry.name
            if entry.is_dir():
                self._merge_directory(entry, target, rollback)
            elif not target.exists() and not target.is_symlink():
                rollback.callback(target.unlink, missing_ok=True)
                shutil.copy2(entry, target)

    async def _post_restore_sync(self, app_state, progress_callback=None) -> list[str]:
        warnings: list[str] = []
        pty_manager = getattr(app_state, "pty_manager", None)
        if pty_manager is not None:
            if progress_callback:
                progress_callback("Closing active terminal sessions")
            for agent_id in list(pty_manager.sessions.keys()):
                await pty_manager.destroy_session(agent_id)

        hermes_version_manager = getattr(app_state, "hermes_version_manager", None)
        if hermes_version_manager is not None:
            async with self.session_factory() as session:
                required = (
                    select(Agent.hermes_version)
                    .where(
                        Agent.is_archived.is_(False), Agent.runtime_type == "hermes", Agent.hermes_version.is_not(None)
                    )
                    .union(
                        select(AppSettings.default_hermes_version).where(
                            AppSettings.default_hermes_version.is_not(None)
                        )
                    )
                )
                versions = (
                    await session.scalars(select(HermesVersion).where(HermesVersion.version.in_(required)))
                ).all()
            for version in versions:
                if (
                    version.version == "bundled"
                    or not version.release_tag
                    or hermes_version_manager.is_installed(version.version)
                ):
                    continue
                try:
                    if progress_callback:
                        progress_callback(f"Installing Hermes runtime {version.version}")
                    await hermes_version_manager.install_version(version.version)
                except Exception as exc:  # noqa: BLE001  # version install best-effort during restore
                    warnings.append(f"Failed to install Hermes runtime '{version.version}': {exc}")

        installation_manager = getattr(app_state, "installation_manager", None)
        if installation_manager is not None:
            async with self.session_factory() as session:
                agents = (await session.execute(select(Agent).where(Agent.is_archived.is_(False)))).scalars().all()
            for agent in agents:
                try:
                    if progress_callback:
                        progress_callback(f"Syncing restored agent {agent.slug}")
                    await installation_manager.sync_agent_installation(agent)
                except Exception as exc:  # noqa: BLE001  # agent sync best-effort during restore
                    warnings.append(f"Failed to sync restored agent '{agent.slug}': {exc}")
        return warnings

    def _serialize_row(self, row: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        mapper = sa_inspect(type(row)).mapper
        for attr in mapper.column_attrs:
            column = attr.columns[0]
            value = getattr(row, attr.key)
            if isinstance(value, datetime):
                payload[column.name] = value.isoformat()
            elif isinstance(value, bytes):
                payload[column.name] = base64.b64encode(value).decode("ascii")
            else:
                payload[column.name] = value
        if isinstance(row, Secret):
            payload.pop("value_enc", None)
        return payload

    def _deserialize_payload(self, model: type, payload: dict[str, Any]) -> dict[str, Any]:
        parsed: dict[str, Any] = {}
        mapper = sa_inspect(model).mapper
        for attr in mapper.column_attrs:
            column = attr.columns[0]
            value = payload.get(column.name)
            if value is None:
                continue
            python_type = getattr(column.type, "python_type", None)
            if python_type is datetime and isinstance(value, str):
                parsed[attr.key] = datetime.fromisoformat(value)
            elif python_type is bytes and isinstance(value, str):
                parsed[attr.key] = base64.b64decode(value.encode("ascii"))
            else:
                parsed[attr.key] = value
        return parsed

    def _write_json(self, archive: zipfile.ZipFile, name: str, payload: Any) -> None:
        archive.writestr(name, json.dumps(payload, ensure_ascii=False, indent=2))

    def _read_json(self, archive: zipfile.ZipFile, name: str) -> Any:
        return json.loads(archive.read(name).decode("utf-8"))

    def _zip_directory(
        self,
        archive: zipfile.ZipFile,
        source_root: Path,
        archive_root: str,
        *,
        exclude_prefixes: list[str] | None = None,
    ) -> None:
        if not source_root.exists():
            return
        exclude_prefixes = [item.strip("/").replace("\\", "/") for item in (exclude_prefixes or [])]
        for path in sorted(source_root.rglob("*")):
            if path.is_dir():
                continue
            rel = path.relative_to(source_root).as_posix()
            if any(rel == prefix or rel.startswith(f"{prefix}/") for prefix in exclude_prefixes):
                continue
            archive.write(path, arcname=f"{archive_root}/{rel}")

    def _encrypt_payload(self, payload: dict[str, Any], passphrase: str) -> dict[str, str]:
        salt = os.urandom(16)
        token = self._build_fernet(passphrase, salt).encrypt(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        return {
            "salt": base64.urlsafe_b64encode(salt).decode("ascii"),
            "token": token.decode("ascii"),
        }

    def _decrypt_payload(self, payload: dict[str, str], passphrase: str) -> dict[str, Any]:
        salt = base64.urlsafe_b64decode(str(payload["salt"]).encode("ascii"))
        token = str(payload["token"]).encode("ascii")
        text = self._build_fernet(passphrase, salt).decrypt(token).decode("utf-8")
        return json.loads(text)

    def _build_fernet(self, passphrase: str, salt: bytes) -> Fernet:
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=390000,
        )
        key = base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))
        return Fernet(key)

    def _secret_vault(self):
        from hermeshq.services.secret_vault import SecretVault

        return SecretVault(self.settings.fernet_key or self.settings.jwt_secret)
