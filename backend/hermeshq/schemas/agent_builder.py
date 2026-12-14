"""Schemas for the AI Agent Builder."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class RequiredConnector(BaseModel):
    slug: str
    name: str
    installed: bool
    required_fields: list[str] = []
    admin_instructions: str


class AgentDraft(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    friendly_name: str | None = Field(None, max_length=128)
    description: str | None = Field(None, max_length=4000)
    runtime_profile: Literal["standard", "technical", "security"] = "standard"
    runtime_type: Literal["hermes", "pi"] = "hermes"
    permission_policy_id: str | None = Field(None, max_length=36)
    system_prompt: str | None = Field(None, max_length=16000)
    connectors: list[str] = Field(default_factory=list, max_length=32)


class AgentBuilderMessage(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    text: str = Field(min_length=1, max_length=4000)
    provider_slug: str | None = Field(None, max_length=64)
    draft: AgentDraft | None = None
    locale: Literal["es", "en"] = "es"


class BuilderOverrides(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    friendly_name: str | None = Field(None, min_length=1, max_length=128)
    description: str | None = Field(None, max_length=4000)
    system_prompt: str | None = Field(None, min_length=1, max_length=16000)
    runtime_type: Literal["hermes", "pi"] | None = None
    runtime_profile: Literal["standard", "technical", "security"] | None = None
    permission_policy_id: str | None = Field(None, max_length=36)
    node_id: str | None = Field(None, max_length=36)
    connectors: list[str] | None = Field(None, max_length=32)


class AgentBuilderTurn(BaseModel):
    assistant_text: str
    draft: AgentDraft
    required_connectors: list[RequiredConnector] = []
    ready_to_create: bool = False


class AgentBuilderSessionCreated(BaseModel):
    session_id: str
    tool_mode: str = "json"


class AgentBuilderFinalizeResult(BaseModel):
    agent_id: str
    agent_name: str
    required_connectors: list[RequiredConnector] = []
    started: bool = False
