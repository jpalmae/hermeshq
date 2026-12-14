import io
import json
from itertools import permutations
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from conftest import requires_database
from fastapi import BackgroundTasks, HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from hermeshq.models.agent import Agent
from hermeshq.models.agent_assignment import AgentAssignment
from hermeshq.models.audit_log import AuditLog
from hermeshq.models.node import Node
from hermeshq.models.permission_policy import PermissionPolicy
from hermeshq.models.provider import ProviderDefinition
from hermeshq.models.user import User
from hermeshq.plugin_templates import hermeshq_guard as guard
from hermeshq.routers import (
    agents_crud,
    agents_runtime,
    internal_control,
    permission_policies,
    providers,
    settings,
    templates,
)
from hermeshq.runtime_runner import NetworkPolicy, current_egress_allowlist
from hermeshq.schemas.agent import AgentUpdate
from hermeshq.schemas.permission_policy import PermissionPolicyCreate, PermissionPolicyUpdate, PermissionTestRequest
from hermeshq.schemas.provider import ProviderUpdate
from hermeshq.schemas.settings import EgressExtrasUpdate
from hermeshq.schemas.template import TemplateCreate
from hermeshq.services import policy_store
from hermeshq.services.agent_diagnostics import model_settings
from hermeshq.services.egress_allowlist import effective_allowlist
from hermeshq.services.egress_policy import politica_de_red
from hermeshq.services.permission_enforcer import PermissionEnforcer, PolicyConfigurationError


class TestRed:
    def test_interseccion_y_exclusiones_en_cualquier_orden(self):
        enforcer = PermissionEnforcer(None)
        policies = [
            PermissionPolicy(name="A", network_rules={"deny_all": True, "allow_domains": [".example.org"]}),
            PermissionPolicy(
                name="B", network_rules={"deny_all": True, "allow_domains": [".sub.example.org", "other.org"]}
            ),
            PermissionPolicy(
                name="C",
                tool_rules={"deny_delegation": True},
                network_rules={"deny_all": False, "deny_domains": ["private.sub.example.org"]},
            ),
        ]
        for order in permutations(policies):
            policy = enforcer._merge_policies(list(order))
            network = NetworkPolicy(**politica_de_red(policy))
            assert network.deny_all and network.allow_domains == [".sub.example.org"]
            assert network.deny_domains == ["private.sub.example.org"]
            assert not enforcer.evaluate_policy(None, policy, "hq_delegate_task", {}).allowed
            for host, allowed in [
                ("sub.example.org", True),
                ("api.sub.example.org", True),
                ("other.org", False),
                ("private.sub.example.org", False),
                ("example.org", False),
            ]:
                result = enforcer.evaluate_policy(None, policy, "terminal", {"command": f"curl 'https://{host}'"})
                assert result.allowed == allowed

    def test_modos_explicitos_y_rechazo_de_reglas_invalidas(self):
        assert PermissionPolicyCreate(name="Tareas").network_rules == {"inherit": True}
        for rules in [
            {"deny_all": "false"},
            {"deny_domains": ["example.org"]},
            {"deny_all": True, "inherit": True},
            {"deny_all": False, "deny_domains": ["*"]},
            {"deny_all": False, "typo": True},
        ]:
            with pytest.raises(ValidationError):
                PermissionPolicyCreate(name="Prueba", network_rules=rules)
        with pytest.raises(ValidationError):
            PermissionPolicyUpdate(tool_rules=None)

    def test_guardia_bloquea_y_recupera_al_volver_el_evaluador(self, monkeypatch):
        monkeypatch.setenv("HERMESHQ_GUARD_FAIL_MODE", "fail-open")
        monkeypatch.delenv("HERMESHQ_AGENT_TOKEN", raising=False)
        assert guard._on_pre_tool_call("terminal", {})["action"] == "block"
        monkeypatch.setenv("HERMESHQ_AGENT_TOKEN", "test")
        monkeypatch.setenv("HERMESHQ_AGENT_ID", "test")
        monkeypatch.setenv("HERMESHQ_INTERNAL_API_URL", "http://backend")
        responses = iter(
            [
                TimeoutError(),
                b"not json",
                [],
                {},
                {"allowed": True},
                {"allowed": True, "requires_approval": True},
                {"allowed": True, "requires_approval": False},
            ]
        )

        def evaluate(*args, **kwargs):
            response = next(responses)
            if isinstance(response, Exception):
                raise response
            return io.BytesIO(response if isinstance(response, bytes) else json.dumps(response).encode())

        monkeypatch.setattr(guard.urllib.request, "urlopen", evaluate)
        for _ in range(6):
            assert guard._on_pre_tool_call("terminal", {})["action"] == "block"
        assert guard._on_pre_tool_call("terminal", {}) is None

    async def test_estado_del_proxy_exige_autenticacion(self, monkeypatch):
        monkeypatch.setenv("RUNTIME_RUNNER_TOKEN", "a" * 48)
        with pytest.raises(HTTPException) as error:
            await current_egress_allowlist("b" * 48)
        assert error.value.status_code == 401


@pytest.mark.integration
@requires_database
class TestPoliticasPostgres:
    async def preparar(self, db):
        admin = User(username="admin", display_name="Administración", password_hash="unused", role="admin")
        operator = User(username="user", display_name="Operación", password_hash="unused", role="user")
        node = Node(name="local", hostname="localhost")
        db.add_all([admin, operator, node])
        await db.flush()
        policy = await policy_store.create(
            db,
            admin,
            PermissionPolicyCreate(
                name="Operaciones",
                tool_rules={"allow": ["*"], "deny": ["write"], "deny_delegation": True},
                path_rules={"allow_paths": ["/workspace/docs/**"]},
                approval_rules={"require_approval_for": ["bash:publish *"], "auto_approve_threshold": "low"},
                network_rules={"deny_all": False, "deny_domains": [".example.org"]},
            ),
        )
        agent = Agent(
            node_id=node.id,
            name="Uno",
            slug="uno",
            workspace_path="work/uno",
            permission_policy_ids=[policy.id],
            approval_mode="off",
            system_scope="admin",
            is_system_agent=True,
        )
        db.add(agent)
        await db.flush()
        db.add(AgentAssignment(user_id=operator.id, agent_id=agent.id))
        await db.commit()
        enforcer = PermissionEnforcer(async_sessionmaker(db.bind, expire_on_commit=False))
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(permission_enforcer=enforcer)), client=None)
        return admin, operator, agent, policy, request

    async def test_roles_referencias_y_autoconcesiones(self, db_session):
        db = db_session
        admin, operator, agent, policy, request = await self.preparar(db)
        extra = await internal_control.control_create_policy(PermissionPolicyCreate(name="Extra"), agent, db)
        assert [p.id for p in await permission_policies.list_policies(operator, db)] == [policy.id]
        with pytest.raises(HTTPException) as hidden:
            await permission_policies.get_policy(extra["id"], operator, db)
        assert hidden.value.status_code == 404
        for change in [
            {"permission_policy_ids": []},
            {"permission_policy_id": extra["id"]},
            {"pi_config": {}},
            {"runtime_type": "pi"},
            {"desktop_access_enabled": True},
            {"approval_mode": "on-request"},
        ]:
            with pytest.raises(HTTPException) as error:
                await agents_crud.update_agent(
                    agent.id, AgentUpdate(**change), request, BackgroundTasks(), operator, db
                )
            assert error.value.status_code == 403
            with pytest.raises(HTTPException) as error:
                internal_control._prohibir_autoconcesion(agent, agent.id, set(change))
            assert error.value.status_code == 403
            with pytest.raises(HTTPException) as error:
                internal_control._prohibir_autoconcesion(
                    SimpleNamespace(id="otro", system_scope="operator"), agent.id, set(change)
                )
            assert error.value.status_code == 403
        with pytest.raises(HTTPException) as error:
            await internal_control.control_update_policy(
                policy.id, PermissionPolicyUpdate(tool_rules={"deny": []}), agent, db
            )
        assert error.value.status_code == 403
        for config in [{"permission_policy_ids": ["missing"]}, {"permission_policy_id": "missing"}]:
            with pytest.raises(HTTPException) as error:
                await agents_crud.update_agent(agent.id, AgentUpdate(**config), request, BackgroundTasks(), admin, db)
            assert error.value.status_code == 422
            with pytest.raises(HTTPException) as error:
                await templates.create_template(TemplateCreate(name="Rota", config=config), admin, db)
            assert error.value.status_code == 422
        await db.refresh(agent)
        await db.refresh(policy)
        assert agent.permission_policy_ids == [policy.id] and agent.permission_policy_id is None
        assert agent.runtime_type == "hermes" and not agent.desktop_access_enabled and agent.approval_mode == "off"
        assert policy.tool_rules["deny"] == ["write"]
        event = await db.scalar(select(AuditLog).where(AuditLog.target_id == extra["id"]))
        assert event.actor_role == "agent" and event.details["agent_id"] == agent.id

    async def test_historial_reversion_concurrencia_y_dependencias(self, db_session):
        db = db_session
        admin, _, agent, policy, _ = await self.preparar(db)
        initial = policy_store.snapshot(policy)
        revision = policy.updated_at
        template = await templates.create_template(
            TemplateCreate(name="Oficina", config={"permission_policy_ids": [policy.id]}), admin, db
        )
        await permission_policies.update_policy(
            policy.id, PermissionPolicyUpdate(name="Nuevo", expected_updated_at=revision), admin, db
        )
        assert policy_store.snapshot(policy) == {**initial, "name": "Nuevo"}
        with pytest.raises(HTTPException) as error:
            await policy_store.update(
                db, admin, policy.id, PermissionPolicyUpdate(name="Otro", expected_updated_at=revision)
            )
        assert error.value.status_code == 409
        impact = await permission_policies.policy_impact(policy.id, admin, db)
        assert impact["agents"] == ["Uno"] and impact["templates"] == ["Oficina"]
        restored = await permission_policies.restore_policy(policy.id, impact["history"][0]["id"], admin, db)
        assert policy_store.snapshot(restored) == initial
        await policy_store.update(db, admin, policy.id, PermissionPolicyUpdate(tool_rules={"allow": ["read"]}))
        assert policy.tool_rules["deny_delegation"] and policy.tool_rules["deny"] == ["write"]
        for refs in ([policy.id], []):
            agent.permission_policy_ids = refs
            await db.commit()
            with pytest.raises(HTTPException) as error:
                await policy_store.delete(db, admin, policy.id)
            assert error.value.status_code == 409
        await templates.delete_template(template.id, admin, db)
        await policy_store.delete(db, admin, policy.id)
        assert await db.get(PermissionPolicy, policy.id) is None

    async def test_simulacion_y_ejecucion_con_solo_adicionales(self, db_session):
        db = db_session
        admin, operator, agent, policy, request = await self.preparar(db)
        before = await model_settings(db, agent)
        for tool, args, allowed, approval in [
            ("bash", {"command": "curl https://private.example.org"}, False, False),
            ("bash", {"command": "curl https://public.example.net"}, True, False),
            ("bash", {"command": "publish docs"}, False, True),
            ("read_file", {"path": "docs/index.md"}, True, False),
            ("read_file", {"path": "notes/index.md"}, False, False),
            ("hq_delegate_task", {}, False, False),
        ]:
            payload = PermissionTestRequest(tool=tool, input=args)
            public = await agents_runtime.test_permission(agent.id, payload, request, operator, db)
            control = await internal_control.control_test_permission(agent.id, payload, request, agent, db)
            runtime = await internal_control.evaluate_pi_permission(request, payload, agent, db, None)
            assert public == control == runtime
            assert (public.allowed, public.requires_approval) == (allowed, approval)
        for host, allowed in [("example.net", True), ("dev.example.org", False), ("127.0.0.1", False)]:
            payload = PermissionTestRequest(tool="network", input={"host": host})
            assert (await agents_runtime.test_permission(agent.id, payload, request, operator, db)).allowed == allowed
        await policy_store.update(db, admin, policy.id, PermissionPolicyUpdate(network_rules={"inherit": True}))
        assert (await model_settings(db, agent)) != before
        assert policy.network_rules == {"inherit": True}
        agent.permission_policy_ids = ["missing"]
        await db.commit()
        assert (await agents_runtime.get_effective_permissions(agent.id, request, admin, db)).policy_error
        with pytest.raises(PolicyConfigurationError):
            await request.app.state.permission_enforcer.get_policy(agent)
        result = await agents_runtime.test_permission(agent.id, PermissionTestRequest(tool="read"), request, admin, db)
        assert not result.allowed

    async def test_proveedor_proxy_desfase_y_reintento(self, db_session, monkeypatch):
        db = db_session
        admin, _, agent, _, request = await self.preparar(db)
        monkeypatch.setattr(settings.settings, "runtime_egress_allowlist", ".example.org")
        db.add(ProviderDefinition(name="Modelo", slug="qa", runtime_provider="qa", base_url="https://a.example.org"))
        agent.provider = "qa"
        agent.permission_policy_ids = []
        await db.commit()
        before = await model_settings(db, agent)
        result = await providers.update_provider(
            "qa", ProviderUpdate(base_url="https://model.example.net"), request, admin, db
        )
        assert result.egress_notice and (await model_settings(db, agent)) != before
        assert await effective_allowlist(db, settings.settings) == [".example.org"]
        client = AsyncMock()
        request.app.state.runtime_runner_client = client
        client.read_egress_allowlist.side_effect = [
            TimeoutError(),
            [".example.org"],
            ["model.example.net", ".example.org"],
        ]
        client.push_egress_allowlist.side_effect = [TimeoutError(), None]
        offline = await settings.read_egress(request, admin, db)
        assert not offline.applied and offline.proxy_revision is None
        saved = await settings.update_egress_extras(
            request, EgressExtrasUpdate(extras=["model.example.net"]), admin, db
        )
        assert not saved.applied and saved.revision != saved.proxy_revision
        synced = await settings.sync_egress(request, admin, db)
        assert synced.applied and synced.revision == saved.revision == synced.proxy_revision
        client.push_egress_allowlist.assert_awaited_with([".example.org", "model.example.net"])
        assert synced.history[0].added == ["model.example.net"] and synced.history[0].actor == admin.username
        with pytest.raises(HTTPException) as conflict:
            await settings.update_egress_extras(
                request, EgressExtrasUpdate(extras=[], expected_revision=offline.revision), admin, db
            )
        assert conflict.value.status_code == 409
