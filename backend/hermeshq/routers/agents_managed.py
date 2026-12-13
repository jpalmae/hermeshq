"""Agent managed integration endpoints – test and action execution."""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.core.security import ensure_agent_access, get_current_user, require_admin
from hermeshq.database import get_db_session
from hermeshq.models.activity import ActivityLog
from hermeshq.models.secret import Secret
from hermeshq.models.user import User
from hermeshq.routers.agents_shared import _load_enabled_integration_slugs
from hermeshq.schemas.managed_integration import (
    ManagedIntegrationActionRequest,
    ManagedIntegrationActionResult,
    ManagedIntegrationTestRequest,
    ManagedIntegrationTestResult,
)
from hermeshq.services.agent_diagnostics import record_check
from hermeshq.services.managed_capabilities import get_managed_integration
from hermeshq.services.managed_integration_actions import ManagedIntegrationActionError, run_managed_integration_action
from hermeshq.services.managed_integration_health import ManagedIntegrationTestError, test_managed_integration

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/agents", tags=["agents"])


@router.post("/{agent_id}/integrations/{integration_slug}/sample")
async def voice_sample(
    agent_id: str,
    integration_slug: str,
    install: bool = False,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    from hermeshq.services.managed_integration_config import build_trusted_integration_config
    from hermeshq.services.voice import DEFAULT_PIPER_VOICE, install_piper_voice, synthesize

    agent = await ensure_agent_access(db, current_user, agent_id)
    if integration_slug not in {"voice-local", "voice-edge"}:
        raise HTTPException(status_code=404, detail="No voice sample for this integration")
    integration = get_managed_integration(integration_slug, await _load_enabled_integration_slugs(db))
    cfg = build_trusted_integration_config(agent, integration_slug, integration) if integration else None
    if not integration or cfg is None or cfg.get("tts_enabled", "true").lower() != "true":
        raise HTTPException(status_code=409, detail="Enable text-to-speech first")
    local = integration_slug == "voice-local"
    voice = cfg.get("tts_voice") or (DEFAULT_PIPER_VOICE if local else "es-MX-JorgeNeural")
    try:
        if local and install:
            await asyncio.wait_for(install_piper_voice(voice), timeout=120)
        text = "Esta es una prueba de voz." if voice.startswith("es") else "This is a voice sample."
        audio = await asyncio.wait_for(synthesize(text, voice=voice, engine=integration_slug), timeout=45)
    except ValueError as exc:
        await record_check(db, agent, integration, "synthesis", "problem")
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        await record_check(db, agent, integration, "synthesis", "problem")
        logger.warning("Voice sample failed for %s: %s", integration_slug, type(exc).__name__)
        raise HTTPException(
            status_code=502, detail="No audio generated. Verify the selected voice and connection."
        ) from exc
    await record_check(db, agent, integration, "synthesis", "ok")
    return Response(content=audio, media_type="audio/wav" if local else "audio/mpeg", headers={"X-Voice": voice})


@router.post("/{agent_id}/integrations/{integration_slug}/test", response_model=ManagedIntegrationTestResult)
async def test_agent_integration(
    agent_id: str,
    integration_slug: str,
    payload: ManagedIntegrationTestRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> ManagedIntegrationTestResult:
    agent = await ensure_agent_access(db, current_user, agent_id)

    async def _resolve_secret(secret_ref: str) -> str | None:
        result = await db.execute(select(Secret).where(Secret.name == secret_ref))
        secret = result.scalar_one_or_none()
        if not secret:
            return None
        return request.app.state.secret_vault.decrypt(secret.value_enc)

    enabled_integration_slugs = await _load_enabled_integration_slugs(db)
    package = get_managed_integration(integration_slug, enabled_integration_slugs)
    try:
        success, message, details = await test_managed_integration(
            agent,
            integration_slug,
            enabled_integration_slugs,
            _resolve_secret,
        )
        if package:
            scope = (details or {}).get("check")
            if scope not in {"configuration", "dependencies", "scaffold", "provider", "package"}:
                scope = "package"
            outcome = "unknown" if (details or {}).get("unverified") else "ok" if success else "problem"
            await record_check(db, agent, package, scope, outcome)
        return ManagedIntegrationTestResult(success=success, message=message, details=details)
    except ManagedIntegrationTestError as exc:
        if package and integration_slug in (agent.integration_configs or {}):
            await record_check(db, agent, package, "package", "problem")
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post(
    "/{agent_id}/integrations/{integration_slug}/actions/{action_slug}", response_model=ManagedIntegrationActionResult
)
async def run_agent_integration_action(
    agent_id: str,
    integration_slug: str,
    action_slug: str,
    payload: ManagedIntegrationActionRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> ManagedIntegrationActionResult:
    agent = await ensure_agent_access(db, current_user, agent_id)

    async def _resolve_secret(secret_ref: str) -> str | None:
        result = await db.execute(select(Secret).where(Secret.name == secret_ref))
        secret = result.scalar_one_or_none()
        if not secret:
            return None
        return request.app.state.secret_vault.decrypt(secret.value_enc)

    try:
        enabled_integration_slugs = await _load_enabled_integration_slugs(db)
        success, message, details = await run_managed_integration_action(
            agent,
            integration_slug,
            action_slug,
            payload.arguments,
            enabled_integration_slugs,
            _resolve_secret,
        )
    except ManagedIntegrationActionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    issue_count = 0
    if isinstance(details, dict):
        issue_count = int(details.get("issue_count") or 0)
    severity = "error" if not success else "warning" if issue_count else "info"
    db.add(
        ActivityLog(
            agent_id=agent.id,
            event_type=f"security.{integration_slug}.{action_slug}",
            severity=severity,
            message=message,
            details={
                "integration_slug": integration_slug,
                "action_slug": action_slug,
                "success": success,
                "summary": details,
            },
        )
    )
    await db.commit()
    return ManagedIntegrationActionResult(success=success, message=message, details=details)
