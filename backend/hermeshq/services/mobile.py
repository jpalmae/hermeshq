from __future__ import annotations

import asyncio
import json
import logging
import re
from base64 import urlsafe_b64decode
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import http_ece
import httpx
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from hermeshq.config import get_settings
from hermeshq.core.security import get_accessible_agent_ids, is_admin
from hermeshq.models.agent import Agent
from hermeshq.models.aprobacion import Aprobacion
from hermeshq.models.base import utcnow
from hermeshq.models.board import BoardTask
from hermeshq.models.mobile import MobileDevice
from hermeshq.models.task import Task
from hermeshq.models.user import User
from hermeshq.services.board import visible_channels
from hermeshq.services.task_visibility import execution_clause, task_visibility_clause

logger = logging.getLogger(__name__)
PUSH_API = "https://exp.host/--/api/v2/push"
LABELS = {
    "test": ("Notificaciones activas", "Notifications enabled"),
    "approval": ("Decisión pendiente", "Approval needed"),
    "blocked": ("Tarea bloqueada", "Blocked task"),
    "offline": ("Agente no disponible", "Agent unavailable"),
    "recovered": ("Agente recuperado", "Agent recovered"),
    "failed": ("Ejecución fallida", "Run failed"),
    "scheduled": ("Falló una programación", "Scheduled run failed"),
    "long": ("Ejecución prolongada", "Long-running task"),
    "completed": ("Tarea completada", "Task completed"),
}
CRITICAL = {"approval", "offline", "failed", "scheduled", "blocked"}


async def alerts(db: AsyncSession, user: User) -> list[dict]:
    now = utcnow()
    accessible = await get_accessible_agent_ids(db, user)
    channels = [c.id for c in await visible_channels(db, user)]
    result = []

    def add(kind: str, ref: str, title: str, at: datetime) -> None:
        result.append({"kind": kind, "ref": ref, "title": title, "at": at.isoformat(), "critical": kind in CRITICAL})

    approvals = await db.scalars(
        select(Aprobacion).where(
            Aprobacion.propietario_user_id == user.id,
            Aprobacion.estado == "pendiente",
            Aprobacion.expira_en > now,
            Aprobacion.agent_id.in_(accessible),
        )
    )
    for approval in approvals:
        add("approval", approval.id, approval.tipo_accion, approval.creado_en)
    blocked = await db.scalars(
        select(BoardTask).where(BoardTask.channel_id.in_(channels), BoardTask.status == "blocked")
    )
    for item in blocked:
        add("blocked", item.id, item.title, item.last_activity_at)
    agents = await db.scalars(
        select(Agent).where(
            Agent.id.in_(accessible), Agent.is_archived.is_(False), Agent.status.in_(("error", "stopped"))
        )
    )
    for agent in agents:
        add("offline", agent.id, agent.friendly_name or agent.name, agent.updated_at)
    jobs = select(
        Task.id,
        Task.status,
        Task.title,
        Task.started_at,
        Task.completed_at,
        Task.metadata_json["scheduled_task_id"].as_string(),
    ).where(
        execution_clause(),
        Task.agent_id.in_(accessible),
        or_(
            (Task.status == "running") & (Task.started_at < now - timedelta(minutes=15)),
            (Task.completed_at >= now - timedelta(days=1))
            & ((Task.status == "failed") | ((Task.status == "completed") & (Task.priority <= 2))),
        ),
    )
    if not is_admin(user):
        jobs = jobs.where(task_visibility_clause(user.id))
    for task_id, status, title, started, completed, schedule in await db.execute(
        jobs.order_by(Task.completed_at.desc(), Task.id).limit(100)
    ):
        kind = "long" if status == "running" else "scheduled" if schedule and status == "failed" else status
        add(kind, task_id, title or task_id[:8], completed or started)
    return sorted(result, key=lambda row: (row["critical"], row["at"]), reverse=True)


def alert_keys(items: list[dict]) -> dict[str, str]:
    return {f"{item['kind']}:{item['ref']}": item["at"] for item in items}


def quiet(prefs: dict, now: datetime) -> bool:
    start, end = int(prefs["start"]), int(prefs["end"])
    hour = now.astimezone(ZoneInfo(prefs["timezone"])).hour
    return start <= hour < end if start <= end else hour >= start or hour < end


async def publish_ntfy(client: httpx.AsyncClient, device: MobileDevice, kind: str, ref: str) -> None:
    topic = device.token.removeprefix("ntfy:")
    if not re.fullmatch(r"up[A-Za-z0-9]{12}", topic):
        raise ValueError("Invalid UnifiedPush topic")
    prefs = device.preferences
    data = {
        "kind": kind,
        "ref": ref,
        "binding": prefs["binding"],
        "body": LABELS[kind][int(prefs["language"] == "en")],
        "expires": int(utcnow().timestamp()) + 900,
    }
    encrypted = http_ece.encrypt(
        json.dumps(data, separators=(",", ":")).encode(),
        private_key=ec.generate_private_key(ec.SECP256R1()),
        dh=urlsafe_b64decode(prefs["p256dh"] + "="),
        auth_secret=urlsafe_b64decode(prefs["auth"] + "=="),
        version="aes128gcm",
    )
    response = await client.post(
        f"http://ntfy:8080/{topic}?up=1",
        content=encrypted,
        headers={"Content-Type": "application/octet-stream", "X-Firebase": "no"},
    )
    response.raise_for_status()


async def notify(db: AsyncSession, device: MobileDevice, user: User, client: httpx.AsyncClient) -> None:
    prefs = device.preferences
    if device.receipts and not await check_receipts(db, device, client):
        return
    if quiet(prefs, utcnow()):
        return
    current = alert_keys(await alerts(db, user))
    pending = [key for key, value in current.items() if value != device.observed.get(key)]
    previous = {k.split(":", 1)[1] for k in device.observed if k.startswith("offline:") and k not in current}
    if previous:
        ids = previous & await get_accessible_agent_ids(db, user)
        running = await db.scalars(
            select(Agent.id).where(Agent.id.in_(ids), Agent.status == "running", Agent.is_archived.is_(False))
        )
        pending += [f"recovered:{agent_id}" for agent_id in running]
    messages: list[dict] = []
    for key in pending:
        kind, ref = key.split(":", 1)
        if prefs["critical_only"] and kind not in CRITICAL:
            continue
        messages.append(
            {
                "to": device.token,
                "title": "SixAgentic",
                "body": LABELS[kind][int(prefs["language"] == "en")],
                "data": {"kind": kind, "ref": ref, "binding": prefs["binding"]},
                "priority": "high" if kind in CRITICAL else "default",
                "sound": "default",
                "channelId": "operations",
                "ttl": 900,
            }
        )
    if messages and device.token.startswith("ntfy:"):
        for index, msg in enumerate(messages):
            data = msg["data"]
            if index < 10:
                try:
                    await publish_ntfy(client, device, data["kind"], data["ref"])
                    continue
                except httpx.HTTPError:
                    logger.warning("UnifiedPush delivery unavailable; will retry")
            if data["kind"] == "recovered":
                prior = "offline:" + data["ref"]
                current[prior] = device.observed[prior]
            else:
                current.pop(f"{data['kind']}:{data['ref']}", None)
    elif messages:
        response = await client.post(f"{PUSH_API}/send", json=messages[:10])
        response.raise_for_status()
        tickets = response.json()["data"]
        if any(ticket.get("details", {}).get("error") == "DeviceNotRegistered" for ticket in tickets):
            await db.delete(device)
            return
        if len(tickets) != min(10, len(messages)):
            raise ValueError("Push rejected")
        receipts = device.receipts.copy()
        for index, msg in enumerate(messages):
            if index < len(tickets) and tickets[index].get("status") == "ok":
                if ticket_id := tickets[index].get("id"):
                    receipts[ticket_id] = int(utcnow().timestamp())
                continue
            if index < len(tickets):
                logger.warning("Expo rejected a push: %s", tickets[index].get("details", {}).get("error", "unknown"))
            key = f"{msg['data']['kind']}:{msg['data']['ref']}"
            if key.startswith("recovered:"):
                prior = "offline:" + msg["data"]["ref"]
                current[prior] = device.observed[prior]
            else:
                current.pop(key, None)
        device.receipts = receipts
    device.observed = current


async def check_receipts(db: AsyncSession, device: MobileDevice, client: httpx.AsyncClient) -> bool:
    now = int(utcnow().timestamp())
    pending = {key: at for key, at in device.receipts.items() if now - at < 86400}
    due = [key for key, at in pending.items() if now - at >= 900][:300]
    if due:
        try:
            response = await client.post(f"{PUSH_API}/getReceipts", json={"ids": due})
            response.raise_for_status()
            results = response.json()["data"]
        except (httpx.HTTPError, ValueError, KeyError):
            logger.warning("Expo receipts unavailable; will retry")
        else:
            for key in due:
                receipt = results.get(key)
                if not receipt:
                    continue
                pending.pop(key)
                if receipt.get("status") == "error":
                    reason = receipt.get("details", {}).get("error", "unknown")
                    if reason == "DeviceNotRegistered":
                        await db.delete(device)
                        return False
                    logger.warning("Expo delivery failed: %s", reason)
    device.receipts = pending
    return True


async def push_loop(factory) -> None:
    access_token = get_settings().expo_push_access_token.strip()
    headers = {"Authorization": f"Bearer {access_token}"} if access_token else {}
    logger.info("Mobile push worker started (Expo, 45s interval)")
    while True:
        await asyncio.sleep(45)
        try:
            async with factory() as db:
                await db.execute(delete(MobileDevice).where(MobileDevice.expires_at <= utcnow()))
                tokens = list(await db.scalars(select(MobileDevice.token)))
                await db.commit()
            if not tokens:
                continue
            async with (
                httpx.AsyncClient(timeout=8, headers=headers) as client,
                httpx.AsyncClient(timeout=8, trust_env=False) as ntfy,
            ):
                for token in tokens:
                    try:
                        async with factory() as db:
                            device = await db.scalar(
                                select(MobileDevice)
                                .where(MobileDevice.token == token)
                                .with_for_update(skip_locked=True)
                            )
                            if not device:
                                continue
                            user = await db.get(User, device.user_id)
                            if user and user.is_active:
                                await notify(db, device, user, ntfy if token.startswith("ntfy:") else client)
                            else:
                                await db.delete(device)
                            await db.commit()
                    except httpx.HTTPStatusError as exc:
                        logger.warning("Expo push service returned HTTP %s", exc.response.status_code)
                    except Exception:
                        logger.warning("Could not deliver mobile alerts")
        except Exception:
            logger.exception("Mobile alert scan failed")
