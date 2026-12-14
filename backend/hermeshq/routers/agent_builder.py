import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.core.security import require_admin
from hermeshq.database import get_db_session
from hermeshq.models.user import User
from hermeshq.schemas.agent_builder import (
    AgentBuilderFinalizeResult,
    AgentBuilderMessage,
    AgentBuilderSessionCreated,
    AgentBuilderTurn,
    BuilderOverrides,
)
from hermeshq.services.agent_builder import (
    create_builder_session,
    finalize_agent_from_draft,
    get_builder_session,
    process_builder_message,
)

router = APIRouter()


@router.post("/agent-builder/sessions", response_model=AgentBuilderSessionCreated)
async def create_session(user: User = Depends(require_admin)):
    session = create_builder_session(user.id)
    return AgentBuilderSessionCreated(session_id=session.session_id)


@router.post("/agent-builder/sessions/{session_id}/message", response_model=AgentBuilderTurn)
async def send_message(
    session_id: str,
    payload: AgentBuilderMessage,
    request: Request,
    db: AsyncSession = Depends(get_db_session),
    user: User = Depends(require_admin),
):
    session = get_builder_session(session_id, user.id)
    if session.lock.locked():
        raise HTTPException(409, "builder_busy")
    async with session.lock:
        turn = await process_builder_message(session, payload, db)
    if request.headers.get("accept") == "application/json":
        return turn

    async def event_stream():
        for offset in range(0, len(turn.assistant_text), 80):
            data = json.dumps({"type": "delta", "text": turn.assistant_text[offset : offset + 80]})
            yield f"data: {data}\n\n"
        data = json.dumps({"type": "turn", "turn": turn.model_dump()})
        yield f"data: {data}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post("/agent-builder/sessions/{session_id}/finalize", response_model=AgentBuilderFinalizeResult)
async def finalize_agent(
    session_id: str,
    request: Request,
    overrides: BuilderOverrides | None = None,
    db: AsyncSession = Depends(get_db_session),
    user: User = Depends(require_admin),
):
    session = get_builder_session(session_id, user.id)
    if session.lock.locked():
        raise HTTPException(409, "builder_busy")
    async with session.lock:
        return await finalize_agent_from_draft(session, db, request.app.state, overrides or BuilderOverrides())
