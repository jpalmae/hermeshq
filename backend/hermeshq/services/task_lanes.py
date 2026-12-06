from __future__ import annotations

from typing import Any

from sqlalchemy import case, func, or_

from hermeshq.services import admision


def task_class(task: Any) -> str:
    metadata = getattr(task, "metadata_json", None) or {}
    if metadata.get("scheduled"):
        return admision.CRON
    if metadata.get("background_job") or metadata.get("board_task_id"):
        return admision.SEGUNDO_PLANO
    return admision.CHAT


def _flag(model, key: str):
    return func.lower(func.coalesce(model.metadata_json[key].as_string(), "")).in_(("true", "1"))


def _con_clave(model, key: str):
    return func.coalesce(model.metadata_json[key].as_string(), "") != ""


def task_class_expression(model):
    return case(
        (_flag(model, "scheduled"), admision.CRON),
        (or_(_flag(model, "background_job"), _con_clave(model, "board_task_id")), admision.SEGUNDO_PLANO),
        else_=admision.CHAT,
    )
