from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from hermeshq.schemas.common import ORMModel


def _recortar(valor: str) -> str:
    return valor.strip()


class BoardChannelCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    slug: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=4000)
    agent_ids: list[str] = Field(default_factory=list, max_length=200)
    user_ids: list[str] = Field(default_factory=list, max_length=1000)

    @field_validator("name")
    @classmethod
    def _nombre(cls, value: str) -> str:
        return _recortar(value)


class BoardChannelUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    slug: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=4000)

    @field_validator("name")
    @classmethod
    def _nombre(cls, value: str | None) -> str | None:
        return _recortar(value) if value is not None else None


class BoardMembers(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=1000)


class BoardChannelRead(ORMModel):
    id: str
    slug: str
    name: str
    description: str | None
    created_by_user_id: str | None
    next_number: int
    last_activity_at: datetime
    created_at: datetime
    updated_at: datetime
    agent_ids: list[str]
    user_ids: list[str]
    open_tasks: int


class BoardAgentRead(ORMModel):
    id: str
    name: str
    status: str
    is_archived: bool


class BoardUserRead(ORMModel):
    id: str
    username: str
    display_name: str | None


class BoardTaskCreate(BaseModel):
    agent_id: str | None = Field(default=None, min_length=1, max_length=36)
    title: str = Field(min_length=1, max_length=512)
    body: str = Field(default="", max_length=32000)
    priority: int = Field(default=5, ge=0, le=9)
    labels: list[str] = Field(default_factory=list, max_length=50)
    depends_on: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("title")
    @classmethod
    def _titulo(cls, value: str) -> str:
        return _recortar(value)


class BoardTaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=512)
    body: str | None = Field(default=None, max_length=32000)
    priority: int | None = Field(default=None, ge=0, le=9)
    labels: list[str] | None = Field(default=None, max_length=50)

    @field_validator("title")
    @classmethod
    def _titulo(cls, value: str | None) -> str | None:
        return _recortar(value) if value is not None else None


class BoardDependencyAdd(BaseModel):
    depends_on_id: str = Field(min_length=1, max_length=36)


class BoardPostCreate(BaseModel):
    body: str = Field(min_length=1, max_length=32000)

    @field_validator("body")
    @classmethod
    def _cuerpo(cls, value: str) -> str:
        return _recortar(value)


class BoardPostRead(ORMModel):
    id: str
    board_task_id: str
    author_type: str
    author_user_id: str | None
    author_agent_id: str | None
    author_name: str | None
    kind: str
    body: str
    created_at: datetime


class BoardTaskRead(ORMModel):
    id: str
    channel_id: str
    number: int
    title: str
    body: str
    status: str
    priority: int
    labels: list[str]
    created_by_user_id: str | None
    created_by_agent_id: str | None
    assigned_agent_id: str | None
    assigned_agent_name: str | None
    attempt_count: int
    result: str | None
    blocked_reason: str | None
    depends_on: list[int]
    waiting_for: list[int]
    queued_at: datetime
    last_activity_at: datetime
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class BoardTaskDetail(BoardTaskRead):
    posts: list[BoardPostRead]


class BoardTaskPage(BaseModel):
    items: list[BoardTaskRead]
    total: int


class BoardTaskCreateInternal(BaseModel):
    canal: str = Field(min_length=1, max_length=64)
    titulo: str = Field(min_length=1, max_length=512)
    descripcion: str = Field(default="", max_length=32000)
    prioridad: int = Field(default=5, ge=0, le=9)
    depende_de: list[str] = Field(default_factory=list, max_length=50)


class BoardMessageInternal(BaseModel):
    mensaje: str = Field(min_length=1, max_length=32000)


class BoardReasonInternal(BaseModel):
    motivo: str = Field(min_length=1, max_length=2000)


class BoardResultInternal(BaseModel):
    resultado: str = Field(min_length=1, max_length=64000)
