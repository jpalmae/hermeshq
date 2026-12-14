from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from hermeshq.core.security import get_accessible_agent_ids, is_admin
from hermeshq.models.agent import Agent
from hermeshq.models.board import BOARD_TERMINAL_STATUSES, BoardChannelAgent, BoardTask, BoardTaskDep
from hermeshq.models.message import AgentMessage
from hermeshq.models.task import Task
from hermeshq.models.user import User
from hermeshq.schemas.agent_map import AgentMapRead, MapAgent, MapChannel, MapTask, MapTraffic, MapView
from hermeshq.services.avatar import agent_avatar_url
from hermeshq.services.board import visible_channels
from hermeshq.services.task_visibility import execution_clause, task_visibility_clause

TASK_LIMIT = 200


async def _agents(db: AsyncSession, user: User) -> list[MapAgent]:
    runs = select(
        Task.agent_id,
        func.count().filter(Task.status == "running").label("running"),
        func.count().filter(Task.status != "running").label("queued"),
    ).where(Task.status.in_(("pending", "queued", "running")), execution_clause())
    if not is_admin(user):
        runs = runs.where(task_visibility_clause(user.id))
    load = runs.group_by(Task.agent_id).subquery()
    query = (
        select(Agent, load.c.running, load.c.queued)
        .options(
            load_only(
                Agent.name,
                Agent.friendly_name,
                Agent.avatar_filename,
                Agent.updated_at,
                Agent.status,
                Agent.runtime_type,
                Agent.team_tags,
                Agent.supervisor_agent_id,
            )
        )
        .outerjoin(load, Agent.id == load.c.agent_id)
        .where(Agent.is_archived.is_(False))
        .order_by(Agent.name, Agent.id)
    )
    if not is_admin(user):
        query = query.where(Agent.id.in_(await get_accessible_agent_ids(db, user)))
    rows = (await db.execute(query)).all()
    visible = {agent.id for agent, _, _ in rows}
    return [
        MapAgent(
            id=agent.id,
            name=agent.name,
            friendly_name=agent.friendly_name,
            avatar_url=agent_avatar_url(agent),
            has_avatar=bool(agent.avatar_filename),
            status=agent.status,
            runtime_type=agent.runtime_type,
            team_tags=agent.team_tags or [],
            supervisor_agent_id=agent.supervisor_agent_id if agent.supervisor_agent_id in visible else None,
            running=running or 0,
            queued=queued or 0,
        )
        for agent, running, queued in rows
    ]


async def _traffic(db: AsyncSession, agents: set[str]) -> list[MapTraffic]:
    kinds = ("direct", "delegate", "delegate_result", "broadcast")
    recent = (
        select(AgentMessage.from_agent_id, AgentMessage.to_agent_id, AgentMessage.message_type)
        .where(AgentMessage.from_agent_id.in_(agents), AgentMessage.to_agent_id.in_(agents))
        .order_by(AgentMessage.created_at.desc(), AgentMessage.id.desc())
        .limit(300)
        .subquery()
    )
    source, target = recent.c.from_agent_id, recent.c.to_agent_id
    query = (
        select(
            source.label("source"),
            target.label("target"),
            *(func.count().filter(recent.c.message_type == kind).label(kind) for kind in kinds),
            func.count().filter(recent.c.message_type.not_in(kinds)).label("other"),
        )
        .group_by(source, target)
        .order_by(source, target)
    )
    return [MapTraffic.model_validate(row) for row in (await db.execute(query)).mappings()]


async def _tasks(db: AsyncSession, channels: set[str], agents: set[str]) -> tuple[list[MapTask], bool]:
    query = (
        select(
            BoardTask.id,
            BoardTask.channel_id,
            BoardTask.number,
            BoardTask.title,
            BoardTask.status,
            BoardTask.blocked_reason,
            BoardTask.assigned_agent_id,
        )
        .where(BoardTask.channel_id.in_(channels))
        .order_by(BoardTask.status.in_(BOARD_TERMINAL_STATUSES), BoardTask.created_at.desc(), BoardTask.id)
        .limit(TASK_LIMIT + 1)
    )
    rows = (await db.execute(query)).all()
    tasks = {
        row.id: MapTask(
            id=row.id,
            channel_id=row.channel_id,
            number=row.number,
            title=row.title,
            status=row.status,
            blocked_reason=row.blocked_reason,
            assigned=row.assigned_agent_id is not None,
            assigned_agent_id=row.assigned_agent_id if row.assigned_agent_id in agents else None,
            depends_on=[],
            waiting_for=[],
        )
        for row in rows[:TASK_LIMIT]
    }
    if tasks:
        deps = (
            select(BoardTaskDep.task_id, BoardTask.channel_id, BoardTask.number, BoardTask.status)
            .join(BoardTask, BoardTask.id == BoardTaskDep.depends_on_task_id)
            .where(BoardTaskDep.task_id.in_(tasks))
            .order_by(BoardTask.number)
        )
        for task_id, channel_id, number, status in await db.execute(deps):
            task = tasks[task_id]
            if task.channel_id == channel_id:
                task.depends_on.append(number)
                if status != "done":
                    task.waiting_for.append(number)
    return list(tasks.values()), len(rows) > TASK_LIMIT


async def read_map(db: AsyncSession, user: User, view: MapView, channel_id: str | None) -> AgentMapRead:
    agents = await _agents(db, user)
    ids = {a.id for a in agents}
    channels = {c.id: MapChannel(id=c.id, name=c.name, agent_ids=[]) for c in await visible_channels(db, user)}
    if channels and ids:
        links = select(BoardChannelAgent.channel_id, BoardChannelAgent.agent_id).where(
            BoardChannelAgent.channel_id.in_(channels), BoardChannelAgent.agent_id.in_(ids)
        )
        for cid, aid in await db.execute(links):
            channels[cid].agent_ids.append(aid)
    scope = set(channels)
    if channel_id:
        scope.intersection_update({channel_id})
    tasks, truncated = await _tasks(db, scope, ids) if view == "dependencies" and scope else ([], False)
    return AgentMapRead(
        agents=agents,
        channels=list(channels.values()),
        traffic=await _traffic(db, ids) if view == "communication" and ids else [],
        tasks=tasks,
        truncated=truncated,
    )
