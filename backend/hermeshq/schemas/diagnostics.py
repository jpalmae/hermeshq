from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class DiagnosticCheck(BaseModel):
    area: str
    status: Literal["ok", "problem", "unknown", "stale", "pending", "configured"]
    reason: str
    value: str | None = None
    target: str | None = None
    checked_at: datetime | None = None
    task_id: str | None = None
    scope: str | None = None


class AgentDiagnostics(BaseModel):
    checked_at: datetime
    checks: list[DiagnosticCheck]
    toolsets: list[str]
    excluded: list[str]
    full_access: bool
    observed: list[str]
