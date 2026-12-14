import asyncio
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.config import get_settings
from hermeshq.models.app_settings import AppSettings
from hermeshq.models.node import Node
from hermeshq.models.provider import ProviderDefinition
from hermeshq.schemas.agent import AgentCreate
from hermeshq.schemas.agent_builder import (
    AgentBuilderFinalizeResult,
    AgentBuilderMessage,
    AgentBuilderTurn,
    AgentDraft,
    BuilderOverrides,
    RequiredConnector,
)
from hermeshq.services.agent_factory import create_agent_from_config
from hermeshq.services.audit import record_audit
from hermeshq.services.credentials import resolve_secret_value
from hermeshq.services.managed_capabilities import list_available_integration_packages
from hermeshq.services.secret_vault import build_vault_from_settings

logger = logging.getLogger(__name__)

BUILDER_SYSTEM_PROMPT = """Design an agent for HermesHQ. Return one JSON object, without code fences, XML or tools:
{"assistant_text":"Short explanation in the user's language","draft":{"friendly_name":"Display name",
"description":"Purpose","system_prompt":"Detailed instructions for the agent in the user's language",
"runtime_type":"hermes","connectors":[]}}
Propose the complete draft on the first turn whenever possible. If the goal really needs clarification,
ask one concise question in assistant_text and set draft to null. Never claim you created or started anything.
On revisions return the complete updated draft, preserving the user's edits unless asked to change them.
Use hermes unless Pi is requested or strict sandboxing is needed. Do not choose permissions or credentials.
The standard profile supports files, web, documents and delegation. Terminal access requires a manual profile change.
Default to connectors: []. Only include a catalog slug for an external service that the user needs.
Do not add connectors for web research, files, reports or delegation. Channels (Telegram, WhatsApp, SixAgentic, Teams,
Google Chat), schedules and credentials require separate setup. Do not invent connectors or request secrets."""


@dataclass(frozen=True)
class BuilderModel:
    provider: str
    model: str
    base_url: str
    key_ref: str


class Proposal(BaseModel):
    assistant_text: str = Field(min_length=1, max_length=8000)
    draft: AgentDraft | None = None


class BuilderSession:
    def __init__(self, user_id: str):
        self.session_id = uuid.uuid4().hex
        self.user_id = user_id
        self.history: list[dict[str, str]] = []
        self.draft = AgentDraft()
        self.last_used = time.monotonic()
        self.lock = asyncio.Lock()
        self.model: BuilderModel | None = None
        self.provider_slug: str | None = None
        self.result: AgentBuilderFinalizeResult | None = None

    def expired(self) -> bool:
        return not self.lock.locked() and time.monotonic() - self.last_used > 1800


_sessions: dict[str, BuilderSession] = {}


def create_builder_session(user_id: str) -> BuilderSession:
    for key in [key for key, session in _sessions.items() if session.expired()]:
        del _sessions[key]
    session = BuilderSession(user_id)
    _sessions[session.session_id] = session
    return session


def get_builder_session(session_id: str, user_id: str) -> BuilderSession:
    session = _sessions.get(session_id)
    if not session or session.user_id != user_id or session.expired():
        raise HTTPException(404, "builder_expired")
    session.last_used = time.monotonic()
    return session


def _compute_required_connectors(draft: AgentDraft, catalog: dict[str, dict]) -> list[RequiredConnector]:
    result = []
    for slug in dict.fromkeys(draft.connectors):
        pkg = catalog.get(slug)
        if not pkg:
            continue
        installed = bool(pkg["installed"])
        fields = pkg.get("required_fields") or []
        result.append(
            RequiredConnector(
                slug=slug,
                name=pkg["name"],
                installed=installed,
                required_fields=fields,
                admin_instructions="" if installed else f"Settings → Integrations → {pkg['name']}",
            )
        )
    return result


async def _catalog(db: AsyncSession) -> dict[str, dict]:
    settings = await db.get(AppSettings, "default")
    enabled = settings.enabled_integration_packages if settings else []
    return {pkg["slug"]: pkg for pkg in list_available_integration_packages(enabled or [])}


async def resolve_builder_llm(db: AsyncSession, slug: str | None) -> BuilderModel:
    if slug:
        preset = await db.get(ProviderDefinition, slug)
        if not preset or not preset.enabled:
            raise HTTPException(422, "builder_provider")
        provider, model = preset.runtime_provider, preset.default_model
        ref, url = preset.api_key_ref, preset.base_url
    else:
        settings = await db.get(AppSettings, "default")
        if not settings:
            raise HTTPException(422, "builder_provider")
        provider, model = settings.default_provider, settings.default_model
        ref, url = settings.default_api_key_ref, settings.default_base_url
        if not url:
            url = {
                "openrouter": "https://openrouter.ai/api/v1",
                "openai": "https://api.openai.com/v1",
                "openai-api": "https://api.openai.com/v1",
            }.get(provider or "")
    if not provider or not model or not ref or not url or not url.startswith(("https://", "http://")):
        raise HTTPException(422, "builder_provider")
    return BuilderModel(provider, model, url, ref)


def _extract_inline_tool_calls(text: str) -> list[tuple[str, dict]]:
    calls = []
    for block in re.findall(r"<tool_call>\s*(.*?)\s*</tool_call>", text, re.DOTALL):
        fn = re.search(r"<function=(\w+)>", block)
        if not fn:
            continue
        params = {}
        for key, val in re.findall(r"<parameter=(\w+)>\s*(.*?)\s*</parameter>", block, re.DOTALL):
            if val.lower() in ("true", "false"):
                params[key] = val.lower() == "true"
            elif val.startswith(("{", "[")):
                try:
                    params[key] = json.loads(val)
                except ValueError:
                    params[key] = val
            else:
                params[key] = val
        calls.append((fn.group(1), params))
    return calls


def _strip_tool_call_blocks(text: str) -> str:
    clean = re.sub(r"<tool_call>.*?(?:</tool_call>|$)", "", text, flags=re.DOTALL)
    clean = re.sub(r"<parameter=\w+>.*?</parameter>", "", clean, flags=re.DOTALL)
    clean = re.sub(r"</?(?:function|parameter)(?:=\w+)?>", "", clean)
    return re.sub(r"\n{3,}", "\n\n", clean.strip())


def _parse_proposal(raw: str, current: AgentDraft, catalog: dict[str, dict]) -> Proposal:
    text = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    calls = _extract_inline_tool_calls(text)
    if calls:
        draft = next((args for name, args in reversed(calls) if name == "propose_agent_draft"), None)
        if not draft:
            raise ValueError("missing proposal")
        draft.pop("ready_to_create", None)
        draft.pop("name", None)
        if "integration_configs" in draft:
            draft["connectors"] = list(draft.pop("integration_configs"))
        data = {"assistant_text": _strip_tool_call_blocks(text) or draft.get("friendly_name"), "draft": draft}
    else:
        data = json.loads(text.removeprefix("```json").removeprefix("```").removesuffix("```").strip())
    proposal = Proposal.model_validate(data)
    proposal.assistant_text = _strip_tool_call_blocks(proposal.assistant_text)
    if not proposal.assistant_text:
        raise ValueError("empty response")
    if proposal.draft is not None:
        proposed = proposal.draft.model_dump(
            exclude_unset=True, include={"friendly_name", "description", "system_prompt", "runtime_type", "connectors"}
        )
        merged = AgentDraft.model_validate({**current.model_dump(), **proposed})
        if not merged.friendly_name or not merged.system_prompt:
            raise ValueError("incomplete proposal")
        if any(slug not in catalog for slug in merged.connectors):
            raise ValueError("unknown connector")
        proposal.draft = merged
    return proposal


async def process_builder_message(
    session: BuilderSession, payload: AgentBuilderMessage, db: AsyncSession
) -> AgentBuilderTurn:
    if session.result:
        raise HTTPException(409, "builder_finished")
    model = await resolve_builder_llm(db, payload.provider_slug)
    vault = build_vault_from_settings(get_settings())
    key = await resolve_secret_value(db, vault, model.key_ref)
    if not key:
        raise HTTPException(422, "builder_provider")
    catalog = await _catalog(db)
    current = payload.draft or session.draft
    context = {
        "locale": payload.locale,
        "catalog": {slug: pkg["name"] for slug, pkg in catalog.items()},
        "current_draft": current.model_dump(exclude={"permission_policy_id"}),
    }
    history = session.history[-12:] if session.model == model else []
    user = {"role": "user", "content": payload.text}
    messages = [
        {"role": "system", "content": BUILDER_SYSTEM_PROMPT + "\n" + json.dumps(context, ensure_ascii=False)},
        *history,
        user,
    ]
    await db.rollback()
    async with httpx.AsyncClient(timeout=75) as client:
        for attempt in range(2):
            try:
                reply = await client.post(
                    f"{model.base_url.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {key}"},
                    json={"model": model.model, "messages": messages, "max_tokens": 4096, "temperature": 0.2},
                )
            except httpx.HTTPError as exc:
                raise HTTPException(502, "builder_unavailable") from exc
            if not reply.is_success:
                raise HTTPException(502, f"builder_model_{reply.status_code}")
            try:
                raw = reply.json()["choices"][0]["message"]["content"]
                proposal = _parse_proposal(raw or "", current, catalog)
                break
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                if attempt:
                    raise HTTPException(502, "builder_invalid_draft") from exc
                messages.append(
                    {
                        "role": "user",
                        "content": "Return valid JSON in the exact schema. Use only listed connector slugs.",
                    }
                )
    session.draft = proposal.draft or current
    session.history = [*history, user, {"role": "assistant", "content": proposal.assistant_text}]
    session.model = model
    session.provider_slug = payload.provider_slug
    session.last_used = time.monotonic()
    return AgentBuilderTurn(
        assistant_text=proposal.assistant_text,
        draft=session.draft,
        required_connectors=_compute_required_connectors(session.draft, catalog),
        ready_to_create=bool(session.draft.friendly_name and session.draft.system_prompt),
    )


async def finalize_agent_from_draft(
    session: BuilderSession, db: AsyncSession, app_state, overrides: BuilderOverrides
) -> AgentBuilderFinalizeResult:
    if session.result:
        return session.result
    if not session.model or not session.draft.friendly_name or not session.draft.system_prompt:
        raise HTTPException(422, "builder_incomplete")
    values = overrides.model_dump(exclude_unset=True, exclude={"node_id", "connectors"})
    draft = AgentDraft.model_validate({**session.draft.model_dump(), **values})
    if overrides.connectors is not None:
        if not set(overrides.connectors).issubset(draft.connectors):
            raise HTTPException(422, "builder_connector")
        draft.connectors = overrides.connectors
    if not draft.friendly_name or not draft.system_prompt:
        raise HTTPException(422, "builder_incomplete")
    model = await resolve_builder_llm(db, session.provider_slug)
    if model != session.model:
        raise HTTPException(409, "builder_model_changed")
    query = select(Node).where(Node.status == "online").order_by(Node.created_at)
    if overrides.node_id:
        query = query.where(Node.id == overrides.node_id)
    node = await db.scalar(query.limit(1))
    if not node:
        raise HTTPException(422, "builder_node")
    required = _compute_required_connectors(draft, await _catalog(db))
    configs = {c.slug: {} for c in required if c.installed and not c.required_fields}
    payload = AgentCreate(
        node_id=node.id,
        name=draft.friendly_name,
        friendly_name=draft.friendly_name,
        description=draft.description,
        runtime_profile=draft.runtime_profile,
        runtime_type=draft.runtime_type,
        system_prompt=draft.system_prompt,
        permission_policy_id=draft.permission_policy_id,
        integration_configs=configs,
        provider=model.provider,
        model=model.model,
        use_provider_default=False,
        base_url=model.base_url,
        api_key_ref=model.key_ref,
    )
    agent = await create_agent_from_config(
        db=db,
        payload=payload,
        workspace_manager=app_state.workspace_manager,
        hermes_version_manager=app_state.hermes_version_manager,
        commit=False,
    )
    result = AgentBuilderFinalizeResult(agent_id=agent.id, agent_name=agent.name, required_connectors=required)
    await record_audit(
        db,
        actor_id=session.user_id,
        action="agent.created_via_builder",
        target_type="agent",
        target_id=agent.id,
        target_name=agent.name,
        details={"runtime": draft.runtime_type, "profile": draft.runtime_profile, "connectors": draft.connectors},
    )
    await db.commit()
    session.result = result
    try:
        await app_state.supervisor.start_agent(session.result.agent_id)
        session.result.started = True
    except Exception:
        logger.warning("Could not start builder agent %s", session.result.agent_id, exc_info=True)
    return session.result
