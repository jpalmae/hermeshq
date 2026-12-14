from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.core.security import ensure_agent_access, get_current_user, is_admin, require_admin
from hermeshq.database import get_db_session
from hermeshq.models.enrolled_device import EnrolledDevice
from hermeshq.models.user import User
from hermeshq.services.enrollment import EnrollmentError, EnrollmentService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/enrollment", tags=["enrollment"])

DEVICE_TOKEN_HEADER = "X-HermesHQ-Device-Token"


class EnrollRequest(BaseModel):
    agent_id: str
    device_name: str = Field(min_length=1, max_length=128)
    os_info: dict = Field(default_factory=dict)
    guard_fail_mode: str = "fail-closed"


class ActivateRequest(BaseModel):
    os_info: dict = Field(default_factory=dict)


class HeartbeatRequest(BaseModel):
    hermes_version: str | None = None
    bundle_etag: str | None = None


class DeviceRead(BaseModel):
    id: str
    agent_id: str
    user_id: str
    name: str
    os_info: dict
    status: str
    token_version: int
    guard_fail_mode: str
    last_heartbeat: str | None = None
    last_sync_at: str | None = None
    bundle_etag: str | None = None
    hermes_version: str | None = None
    revoked_at: str | None = None
    created_at: str | None = None
    enroll_token: str | None = None


def _service(request: Request) -> EnrollmentService:
    service: EnrollmentService | None = getattr(request.app.state, "enrollment_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="Enrollment service unavailable")
    return service


def _device_read(device: EnrolledDevice) -> DeviceRead:
    def iso(value):
        return value.isoformat() if value else None

    return DeviceRead(
        id=device.id,
        agent_id=device.agent_id,
        user_id=device.user_id,
        name=device.name,
        os_info=device.os_info or {},
        status=device.status,
        token_version=device.token_version,
        guard_fail_mode=device.guard_fail_mode,
        last_heartbeat=iso(device.last_heartbeat),
        last_sync_at=iso(device.last_sync_at),
        bundle_etag=device.bundle_etag,
        hermes_version=device.hermes_version,
        revoked_at=iso(device.revoked_at),
        created_at=iso(getattr(device, "created_at", None)),
    )


async def _resolve_device_from_token(
    request: Request,
    device_token: str | None = Header(default=None, alias=DEVICE_TOKEN_HEADER),
    authorization: str | None = Header(default=None),
) -> EnrolledDevice:
    if not device_token and authorization and authorization.lower().startswith("bearer "):
        device_token = authorization[7:].strip()
    if not device_token:
        raise HTTPException(status_code=401, detail="Missing device token")
    device = await _service(request).resolve_device_by_token(device_token)
    if not device:
        raise HTTPException(status_code=401, detail="Invalid or revoked device token")
    return device


@router.post("/enroll", response_model=DeviceRead, status_code=status.HTTP_201_CREATED)
async def enroll_device(
    payload: EnrollRequest,
    request: Request,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
):
    await ensure_agent_access(db, current_user, payload.agent_id)
    service = _service(request)
    try:
        device, enroll_token = await service.create_enrollment(
            payload.agent_id,
            current_user.id,
            payload.device_name,
            os_info=payload.os_info,
            guard_fail_mode=payload.guard_fail_mode,
        )
    except EnrollmentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    response = _device_read(device).model_dump()
    response["enroll_token"] = enroll_token
    return response


@router.post("/devices/{device_id}/activate")
async def activate_device(
    device_id: str,
    payload: ActivateRequest,
    request: Request,
    enroll_token: str | None = Header(default=None, alias="X-HermesHQ-Enroll-Token"),
):
    if not enroll_token:
        raise HTTPException(status_code=401, detail="Missing enrollment token")
    service = _service(request)
    try:
        device = await service.activate_device(device_id, enroll_token, os_info=payload.os_info)
        device_token = await service.issue_device_token(device.id)
    except EnrollmentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"device": _device_read(device).model_dump(), "device_token": device_token}


@router.get("/devices")
async def list_devices(
    request: Request,
    agent_id: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
):
    if agent_id:
        await ensure_agent_access(db, current_user, agent_id)
    devices = await _service(request).list_devices(agent_id)
    return [_device_read(d).model_dump() for d in devices]


@router.get("/devices/bundle")
async def device_bundle(
    request: Request,
    since: str | None = Query(default=None),
    device: EnrolledDevice = Depends(_resolve_device_from_token),
):
    built = await _service(request).build_bundle(device)
    if since and since == built["etag"]:
        from fastapi.responses import Response

        return Response(status_code=status.HTTP_304_NOT_MODIFIED)
    return built


@router.post("/devices/heartbeat")
async def device_heartbeat(
    request: Request,
    payload: HeartbeatRequest,
    device: EnrolledDevice = Depends(_resolve_device_from_token),
):
    try:
        result = await _service(request).heartbeat(
            device,
            hermes_version=payload.hermes_version,
            bundle_etag=payload.bundle_etag,
        )
    except EnrollmentError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    result["guard_fail_mode"] = device.guard_fail_mode
    return result


@router.get("/devices/{device_id}")
async def get_device(
    device_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
):
    device = await _service(request).get_device(device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    async with request.app.state.session_factory() as db:
        await ensure_agent_access(db, current_user, device.agent_id)
    return _device_read(device).model_dump()


@router.get("/cli")
async def download_enroll_cli():
    from pathlib import Path

    cli_path = Path(__file__).resolve().parents[1] / "cli" / "enroll_device.py"
    if not cli_path.exists():
        raise HTTPException(status_code=404, detail="Enroll CLI not found")
    return Response(
        content=cli_path.read_text(encoding="utf-8"),
        media_type="text/x-python",
        headers={"Content-Disposition": 'attachment; filename="enroll_device.py"'},
    )


@router.delete("/devices/{device_id}", status_code=status.HTTP_200_OK)
async def revoke_device(
    device_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
):
    service = _service(request)
    device = await service.get_device(device_id)
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    async with request.app.state.session_factory() as db:
        await ensure_agent_access(db, current_user, device.agent_id)
    if not is_admin(current_user):
        raise HTTPException(status_code=403, detail="Admin access required to revoke devices")
    revoked = await service.revoke_device(device_id)
    return _device_read(revoked).model_dump()


_LLM_PROXY_RATE_LIMIT = 240
_LLM_RATE_BUCKET: dict[str, list[float]] = {}
_LLM_UA = "hermeshq-llm-proxy/1.0"


def _llm_rate_ok(device_id: str) -> bool:
    import time as _time

    now = _time.monotonic()
    bucket = [ts for ts in _LLM_RATE_BUCKET.get(device_id, []) if now - ts < 3600]
    if len(bucket) >= _LLM_PROXY_RATE_LIMIT:
        _LLM_RATE_BUCKET[device_id] = bucket
        return False
    bucket.append(now)
    _LLM_RATE_BUCKET[device_id] = bucket
    return True


async def _resolve_llm_target(db: AsyncSession, agent, model: str | None = None) -> tuple[str, str]:
    from hermeshq.models.provider import ProviderDefinition
    from hermeshq.services.credentials import resolve_secret_value
    from hermeshq.services.llm_catalog import build_proxy_vault, keyed_providers

    if model and model != agent.model:
        vault = await build_proxy_vault()
        for definition in await keyed_providers(db):
            if model in (definition.available_models or []):
                key = await resolve_secret_value(db, vault, definition.api_key_ref)
                if key:
                    return key, definition.base_url.strip().rstrip("/")

    api_key = None
    if agent.api_key_ref:
        api_key = await resolve_secret_value(db, await build_proxy_vault(), agent.api_key_ref)
    base_url = (agent.base_url or "").strip()
    if not base_url and agent.provider:
        definition = await db.get(ProviderDefinition, agent.provider)
        if definition is not None and definition.base_url:
            base_url = definition.base_url.strip()
    if not base_url:
        base_url = "https://api.openai.com/v1"
    return api_key or "", base_url.rstrip("/")


@router.get("/llm/v1/models")
async def llm_proxy_models(
    device: EnrolledDevice = Depends(_resolve_device_from_token),
    db: AsyncSession = Depends(get_db_session),
):
    from hermeshq.models.agent import Agent
    from hermeshq.services.llm_catalog import model_catalog

    agent = await db.get(Agent, device.agent_id)
    if not agent or agent.is_archived:
        raise HTTPException(status_code=403, detail="Agent is not available")
    ids = await model_catalog(db, agent)
    return {"object": "list", "data": [{"id": m, "object": "model", "owned_by": "hermeshq-proxy"} for m in ids]}


@router.post("/llm/v1/chat/completions")
async def llm_proxy_chat(
    request: Request,
    device: EnrolledDevice = Depends(_resolve_device_from_token),
    db: AsyncSession = Depends(get_db_session),
):
    import httpx

    from hermeshq.models.agent import Agent

    if not _llm_rate_ok(device.id):
        raise HTTPException(status_code=429, detail="LLM rate limit reached for this device")
    agent = await db.get(Agent, device.agent_id)
    if not agent or agent.is_archived:
        raise HTTPException(status_code=403, detail="Agent is not available")
    body = await request.body()
    try:
        requested_model = json.loads(body).get("model")
    except (ValueError, UnicodeDecodeError):
        requested_model = None
    api_key, base_url = await _resolve_llm_target(db, agent, requested_model)
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": request.headers.get("accept", "application/json"),
        "User-Agent": _LLM_UA,
    }
    client = httpx.AsyncClient(timeout=httpx.Timeout(connect=10, read=300, write=60, pool=10))

    async def stream():
        try:
            async with client.stream(
                "POST",
                f"{base_url}/chat/completions",
                content=body,
                headers=headers,
            ) as upstream:
                if upstream.status_code >= 400:
                    error_body = await upstream.aread()
                    yield _llm_error(upstream.status_code, error_body)
                    return
                async for chunk in upstream.aiter_bytes():
                    yield chunk
        except httpx.HTTPError:
            yield _llm_error(502, b'{"detail":"Upstream provider is unreachable"}')
        finally:
            await client.aclose()

    from fastapi.responses import StreamingResponse

    return StreamingResponse(stream(), media_type="application/json")


def _llm_error(status_code: int, body: bytes) -> bytes:
    import json as _json

    try:
        parsed = _json.loads(body)
    except (ValueError, _json.JSONDecodeError):
        parsed = {"detail": body.decode("utf-8", errors="replace")[:300]}
    return _json.dumps({"error": {"proxy": True, "status": status_code, "detail": parsed}}).encode()
