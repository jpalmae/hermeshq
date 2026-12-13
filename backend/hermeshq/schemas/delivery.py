from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator


class DeliveryReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stage: Literal["sent", "received", "read", "failed"]
    reason: Literal["rejected", "unreachable", "timeout", "provider_error", "attachment_error"] | None = None

    @model_validator(mode="after")
    def validate_reason(self):
        if self.reason and self.stage != "failed":
            raise ValueError("Only failed receipts accept a reason")
        return self


class DeliveryRead(BaseModel):
    id: str
    task_id: str | None
    schedule_id: str | None
    origin: str | None
    destination: str | None
    recipient: str | None
    created: datetime
    stage: Literal["pending", "expired", "ack", "sent", "received", "read", "failed"]
    events: dict[str, datetime]
    failure: str | None
