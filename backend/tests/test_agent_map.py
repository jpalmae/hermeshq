import asyncio

import pytest
from conftest import requires_database
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker

from hermeshq.models.agent import Agent
from hermeshq.models.agent_assignment import AgentAssignment
from hermeshq.models.message import AgentMessage
from hermeshq.models.node import Node
from hermeshq.models.task import Task
from hermeshq.models.user import User
from hermeshq.routers.agents_shared import _validate_supervisor
from hermeshq.services import agent_map, board

pytestmark = [pytest.mark.integration, requires_database]


@pytest.fixture
async def fleet(db_session):
    db = db_session
    admin = User(username="admin", role="admin", display_name="Admin", password_hash="x")
    user = User(username="user", role="user", display_name="User", password_hash="x")
    node = Node(name="n", hostname="local")
    db.add_all([user, admin, node])
    await db.flush()
    a, b, private, archived = [
        Agent(node_id=node.id, name=name, slug=name, workspace_path="workspace", system_prompt="confidential")
        for name in ("alpha", "beta", "private", "archived")
    ]
    db.add_all([a, b, private, archived])
    await db.flush()
    archived.is_archived = True
    a.supervisor_agent_id = private.id
    b.supervisor_agent_id = a.id
    db.add_all([AgentAssignment(user_id=user.id, agent_id=agent.id) for agent in (a, b, archived)])
    await db.commit()
    return admin, user, a, b, private, archived


class TestAgentMap:
    async def test_scope_traffic_and_workload(self, db_session, fleet):
        admin, user, a, b, private, archived = fleet
        for source, target, kind in [
            (a, b, "direct"),
            (a, b, "delegate"),
            (b, a, "delegate_result"),
            (b, a, "broadcast"),
            (private, a, "direct"),
            (b, private, "direct"),
            (archived, a, "delegate"),
        ]:
            db_session.add(
                AgentMessage(from_agent_id=source.id, to_agent_id=target.id, message_type=kind, content="confidential")
            )
        for owner, status, metadata in [
            (user, "queued", {}),
            (admin, "running", {}),
            (user, "completed", {}),
            (user, "queued", {"source": "desktop", "platform": "hermeshq"}),
        ]:
            db_session.add(
                Task(
                    agent_id=a.id,
                    created_by_user_id=owner.id,
                    status=status,
                    prompt="confidential",
                    metadata_json=metadata,
                )
            )
        await db_session.commit()
        data = await agent_map.read_map(db_session, user, "communication", None)
        assert [n.id for n in data.agents] == [a.id, b.id]
        assert [n.supervisor_agent_id for n in data.agents] == [None, a.id]
        assert (data.agents[0].running, data.agents[0].queued) == (0, 1)
        assert {(e.source, e.target): (e.direct, e.delegate, e.broadcast) for e in data.traffic} == {
            (a.id, b.id): (1, 1, 0),
            (b.id, a.id): (0, 0, 1),
        }
        assert sum(e.delegate_result for e in data.traffic) == 1
        assert all(secret not in data.model_dump_json() for secret in ("confidential", private.id, archived.id))
        overview = await agent_map.read_map(db_session, admin, "hierarchy", None)
        assert len(overview.agents) == 3
        assert overview.agents[0].running == 1
        assert not overview.traffic

    async def test_board_visibility_waiting_and_truncation(self, db_session, fleet, monkeypatch):
        admin, user, a, _, private, _ = fleet
        db = db_session
        public = await board.create_channel(
            db, name="Shared", user_ids=[user.id], agent_ids=[a.id, private.id], actor=admin
        )
        hidden = await board.create_channel(db, name="Hidden", agent_ids=[a.id], actor=admin)
        await board.create_task(db, hidden[0], title="confidential")
        first = await board.create_task(db, public[0], title="First")
        first.status = "blocked"
        first.assigned_agent_id = private.id
        first.blocked_reason = "Waiting for a decision"
        second = await board.create_task(db, public[0], title="Second", depends_on=["1"])
        await db.commit()
        data = await agent_map.read_map(db, user, "dependencies", None)
        assert all(secret not in data.model_dump_json() for secret in (private.id, "Hidden", "confidential"))
        assert data.channels[0].agent_ids == [a.id]
        items = {item.id: item for item in data.tasks}
        assert items[first.id].assigned and items[first.id].assigned_agent_id is None
        assert items[first.id].blocked_reason == first.blocked_reason
        assert items[second.id].depends_on == items[second.id].waiting_for == [1]
        assert not (await agent_map.read_map(db, user, "dependencies", hidden[0].id)).tasks
        first.status = "done"
        await db.commit()
        monkeypatch.setattr(agent_map, "TASK_LIMIT", 1)
        page = await agent_map.read_map(db, user, "dependencies", public[0].id)
        assert page.truncated and page.tasks[0].id == second.id
        assert page.tasks[0].depends_on == [1] and not page.tasks[0].waiting_for

    async def test_concurrent_reparenting_cannot_form_cycle(self, db_engine, db_session, fleet):
        _, _, a, b, _, archived = fleet
        with pytest.raises(HTTPException, match="cycle"):
            await _validate_supervisor(db_session, a.id, b.id)
        with pytest.raises(HTTPException, match="Archived"):
            await _validate_supervisor(db_session, b.id, archived.id)
        b.supervisor_agent_id = None
        await db_session.commit()
        maker = async_sessionmaker(db_engine[0], expire_on_commit=False)

        async def assign(child, parent):
            async with maker() as session:
                agent = await session.get(Agent, child)
                try:
                    await _validate_supervisor(session, child, parent)
                except HTTPException as exc:
                    return exc.detail
                agent.supervisor_agent_id = parent
                await session.commit()
                return "ok"

        outcomes = await asyncio.gather(assign(a.id, b.id), assign(b.id, a.id))
        assert sorted(outcomes) == ["Hierarchy cycle detected", "ok"]
