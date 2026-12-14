import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from conftest import requires_database
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from hermeshq.models.agent import Agent
from hermeshq.models.app_settings import AppSettings
from hermeshq.models.node import Node
from hermeshq.models.provider import ProviderDefinition
from hermeshq.models.user import User
from hermeshq.schemas.agent_builder import AgentBuilderMessage, AgentDraft, BuilderOverrides
from hermeshq.services import agent_builder as builder


class TestAgentBuilder:
    def test_session_ownership_and_expiry(self):
        session = builder.create_builder_session("first")
        with pytest.raises(HTTPException) as exc:
            builder.get_builder_session(session.session_id, "other")
        assert exc.value.status_code == 404
        assert builder.get_builder_session(session.session_id, "first") is session
        session.last_used -= 1801
        with pytest.raises(HTTPException):
            builder.get_builder_session(session.session_id, "first")

    def test_model_cannot_grant_permissions_or_set_credentials(self):
        data = {
            "assistant_text": "Borrador",
            "draft": {
                "friendly_name": "Ana",
                "system_prompt": "Resume el informe",
                "permission_policy_id": "full-access",
                "runtime_profile": "technical",
            },
        }
        draft = builder._parse_proposal(json.dumps(data), AgentDraft(), {}).draft
        assert draft.runtime_profile == "standard"
        assert draft.permission_policy_id is None
        data["draft"]["api_key_ref"] = "secret"
        with pytest.raises(ValidationError):
            builder._parse_proposal(json.dumps(data), AgentDraft(), {})

    def test_partial_revision_preserves_edited_draft(self):
        original = AgentDraft(friendly_name="Ana", system_prompt="Resume", permission_policy_id="read-only")
        reply = '```json\n{"assistant_text":"Actualizado","draft":{"runtime_type":"pi"}}\n```'
        draft = builder._parse_proposal(reply, original, {}).draft
        assert draft.runtime_type == "pi"
        assert draft.system_prompt == "Resume"
        assert draft.permission_policy_id == "read-only"
        assert original.runtime_type == "hermes"

    def test_rejects_incomplete_or_invented_connectors(self):
        for text in ("   ", "x" * 4001):
            with pytest.raises(ValidationError):
                AgentBuilderMessage(text=text)
        with pytest.raises(ValueError):
            builder._parse_proposal('{"assistant_text":"Listo","draft":{"friendly_name":" "}}', AgentDraft(), {})
        with pytest.raises(ValueError):
            builder._parse_proposal(
                '{"assistant_text":"Listo","draft":{"connectors":["fiction"]}}',
                AgentDraft(friendly_name="Ana", system_prompt="Resume"),
                {},
            )

    @requires_database
    @pytest.mark.integration
    async def test_preset_retry_and_exactly_one_creation(self, db_session, monkeypatch, tmp_path):
        user = User(username="admin", role="admin", display_name="Admin", password_hash="x")
        node = Node(name="local", hostname="local")
        preset = ProviderDefinition(
            slug="selected",
            name="Selected",
            runtime_provider="openai-codex",
            base_url="https://selected.example/v1",
            api_key_ref="selected-key",
            default_model="selected-model",
        )
        db_session.add_all([user, node, preset, AppSettings(default_model="retired")])
        await db_session.commit()
        session = builder.create_builder_session(user.id)
        proposal = json.dumps(
            {
                "assistant_text": "Borrador preparado",
                "draft": {
                    "friendly_name": "Ana",
                    "runtime_type": "pi",
                    "system_prompt": "Resume mi correo",
                    "connectors": ["ms365-mail"],
                },
            }
        )
        success = httpx.Response(200, json={"choices": [{"message": {"content": proposal}}]})
        post = AsyncMock(side_effect=[httpx.Response(200, json={"choices": []}), success, httpx.Response(410)])
        monkeypatch.setattr(httpx.AsyncClient, "post", post)
        monkeypatch.setattr(builder, "resolve_secret_value", AsyncMock(return_value="test-value"))
        msg = AgentBuilderMessage(text="Crea una asistente", provider_slug="selected")
        turn = await builder.process_builder_message(session, msg, db_session)
        assert post.await_count == 2
        assert post.await_args.args[0] == "https://selected.example/v1/chat/completions"
        assert turn.ready_to_create and not turn.required_connectors[0].installed
        with pytest.raises(HTTPException) as error:
            await builder.process_builder_message(session, msg, db_session)
        assert error.value.detail == "builder_model_410"
        assert session.draft == turn.draft and len(session.history) == 2
        state = SimpleNamespace(
            workspace_manager=Mock(create_workspace=Mock(return_value=str(tmp_path))),
            hermes_version_manager=Mock(),
            supervisor=AsyncMock(),
        )
        overrides = BuilderOverrides(friendly_name="María", description="", system_prompt="Solo lectura")
        result = await builder.finalize_agent_from_draft(session, db_session, state, overrides)
        assert await builder.finalize_agent_from_draft(session, db_session, state, overrides) == result
        agent = (await db_session.scalars(select(Agent))).one()
        assert agent.id == result.agent_id and agent.slug == "maria"
        assert agent.runtime_type == "pi" and agent.runtime_profile == "standard"
        assert agent.model == "selected-model" and not agent.use_provider_default
        assert agent.api_key_ref == "selected-key" and agent.base_url == preset.base_url
        assert agent.system_prompt == "Solo lectura" and not agent.integration_configs
        state.supervisor.start_agent.assert_awaited_once_with(agent.id)
