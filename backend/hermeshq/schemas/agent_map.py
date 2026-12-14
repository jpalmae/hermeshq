from typing import Literal

from pydantic import BaseModel

MapView = Literal["hierarchy", "communication", "dependencies"]


class MapAgent(BaseModel):
    id: str
    name: str
    friendly_name: str | None
    avatar_url: str | None
    has_avatar: bool
    status: str
    runtime_type: str
    team_tags: list[str]
    supervisor_agent_id: str | None
    running: int
    queued: int


class MapChannel(BaseModel):
    id: str
    name: str
    agent_ids: list[str]


class MapTraffic(BaseModel):
    source: str
    target: str
    direct: int
    delegate: int
    delegate_result: int
    broadcast: int
    other: int


class MapTask(BaseModel):
    id: str
    channel_id: str
    number: int
    title: str
    status: str
    blocked_reason: str | None
    assigned_agent_id: str | None
    assigned: bool
    depends_on: list[int]
    waiting_for: list[int]


class AgentMapRead(BaseModel):
    agents: list[MapAgent]
    channels: list[MapChannel]
    traffic: list[MapTraffic]
    tasks: list[MapTask]
    truncated: bool
