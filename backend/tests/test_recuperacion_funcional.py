import json
import shutil
import zipfile
from pathlib import Path

import pytest
from conftest import requires_database
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from hermeshq.models.agent import Agent
from hermeshq.models.board import BoardChannel, BoardChannelAgent, BoardChannelUser, BoardPost, BoardTask, BoardTaskDep
from hermeshq.models.node import Node
from hermeshq.models.permission_policy import PermissionPolicy
from hermeshq.models.task import Task
from hermeshq.models.user import User
from hermeshq.schemas.backup import InstanceBackupCreateRequest
from hermeshq.services.instance_backup import LEGACY_SCHEMA_VERSION, InstanceBackupError, InstanceBackupService

pytestmark = [pytest.mark.integration, requires_database]


def _servicio(maker, root):
    svc = InstanceBackupService(maker)
    svc.settings = svc.settings.model_copy(
        update={
            "workspaces_root": root,
            "branding_root": root / "personalizacion" / "marca",
            "hermes_skins_root": root / "_hermes_skins",
            "agent_assets_root": root / "_agent_assets",
            "user_assets_root": root / "_user_assets",
            "integration_packages_root": root / "_integration_packages",
        }
    )
    return svc


class TestRecuperacion:
    @pytest.mark.parametrize("history", [True, False])
    async def test_restaura_instancia_y_rechaza_referencias_rotas(self, db_engine, tmp_path, history, monkeypatch):
        maker = async_sessionmaker(db_engine[0], expire_on_commit=False)
        svc = _servicio(maker, tmp_path / "workspaces_root")
        svc.settings.branding_root.mkdir(parents=True)
        logo = svc.settings.branding_root / "logo.svg"
        logo.write_text("<svg/>")
        folder = tmp_path / "workspaces_root" / "agent-uno"
        folder.mkdir(parents=True)
        (folder / "informe.txt").write_text("resultado")
        async with maker() as db:
            db.add_all(
                [
                    Node(id="n", name="local", hostname="localhost"),
                    User(id="u", username="ana", display_name="Ana", password_hash="test"),
                    PermissionPolicy(id="p", name="base"),
                    PermissionPolicy(id="q", name="extra"),
                    BoardChannel(id="c", slug="equipo", name="Equipo"),
                ]
            )
            await db.flush()
            db.add(
                Agent(
                    id="uno",
                    name="Uno",
                    slug="uno",
                    node_id="n",
                    workspace_path=str(folder),
                    permission_policy_id="p",
                    permission_policy_ids=["q"],
                )
            )
            await db.flush()
            db.add(Task(id="exec", agent_id="uno", prompt="informe", response="hecho", status="completed"))
            db.add_all(
                [
                    BoardChannelAgent(channel_id="c", agent_id="uno"),
                    BoardChannelUser(channel_id="c", user_id="u"),
                    BoardTask(id="a", channel_id="c", number=1, title="A", last_execution_task_id="exec"),
                    BoardTask(id="b", channel_id="c", number=2, title="B"),
                ]
            )
            await db.flush()
            db.add_all(
                [
                    BoardTaskDep(task_id="b", depends_on_task_id="a"),
                    BoardPost(board_task_id="a", author_type="user", author_user_id="u", kind="update", body="ok"),
                ]
            )
            await db.commit()
        pw = "ensayo-local"
        path, _, _ = await svc.create_backup_archive(
            InstanceBackupCreateRequest(passphrase=pw, include_task_history=history)
        )
        validation = await svc.validate_backup_archive(path, pw)
        assert validation.valid, validation.errors
        async with maker() as db:
            for model in [BoardChannel, Agent, PermissionPolicy, Node, User]:
                await db.execute(delete(model))
            await db.commit()
        (folder / "informe.txt").unlink()
        logo.unlink()
        local = svc.settings.workspaces_root / "notas.txt"
        local.write_text("local")
        hidden = svc.settings.workspaces_root / ".local"
        hidden.mkdir()
        orphan = svc.settings.workspaces_root / "huerfano"
        orphan.mkdir()
        (orphan / "viejo.txt").write_text("obsoleto")
        internals = svc.settings.workspaces_root / "_voces"
        internals.mkdir()
        (internals / "es_MX.onnx").write_text("modelo")
        for mode in ["replace", "merge"]:
            if mode == "merge":
                (folder / "informe.txt").write_text("edición posterior")
                async with maker() as db:
                    (await db.get(Agent, "uno")).status = "running"
                    await db.commit()
            await svc.restore_backup_archive(path, pw, mode, None)
            assert not orphan.exists()
            assert local.read_text() == "local"
            assert hidden.is_dir()
            assert logo.read_text() == "<svg/>"
            assert (internals / "es_MX.onnx").read_text() == "modelo"
            async with maker() as db:
                agent = await db.get(Agent, "uno")
                assert (agent.permission_policy_id, agent.permission_policy_ids) == ("p", ["q"])
                assert await db.get(BoardChannelUser, ("c", "u"))
                assert await db.get(BoardChannelAgent, ("c", "uno"))
                assert await db.get(BoardTaskDep, ("b", "a"))
                assert (await db.scalars(select(BoardPost.body))).all() == ["ok"]
                assert (folder / "informe.txt").read_text() == (
                    "resultado" if mode == "replace" else "edición posterior"
                )
                assert agent.status == ("stopped" if mode == "replace" else "running")
                assert (await db.get(BoardTask, "a")).last_execution_task_id == ("exec" if history else None)
                assert bool(await db.get(Task, "exec")) is history
        with monkeypatch.context() as m:

            def fail(*args, **kwargs):
                raise OSError("disk full")

            m.setattr(shutil, "copytree", fail)
            with pytest.raises(OSError, match="disk full"):
                await svc.restore_backup_archive(path, pw, "replace", None)
        assert (folder / "informe.txt").read_text() == "edición posterior"
        async with maker() as db:
            assert (await db.get(Agent, "uno")).status == "running"
        legacy = tmp_path / "legacy.zip"
        omitted = {"permission_policies", *(k for k, _ in svc.ADDED_TABLES)}
        with zipfile.ZipFile(path) as source, zipfile.ZipFile(legacy, "w") as target:
            for member in source.namelist():
                if member in {f"database/{key}.json" for key in omitted}:
                    continue
                data = source.read(member)
                if member == "manifest.json":
                    manifest = json.loads(data)
                    manifest["schema_version"] = LEGACY_SCHEMA_VERSION
                    manifest["warnings"] = []
                    manifest["counts"] = {key: v for key, v in manifest["counts"].items() if key not in omitted}
                    data = json.dumps(manifest).encode()
                if member == "database/agents.json":
                    data = json.dumps(
                        [{**json.loads(data)[0], "permission_policy_id": None, "permission_policy_ids": []}]
                    ).encode()
                target.writestr(member, data)
        checked = await svc.validate_backup_archive(legacy, pw)
        assert checked.valid and "Merge only" in checked.summary.warnings[0]
        with pytest.raises(InstanceBackupError, match="merged"):
            await svc.restore_backup_archive(legacy, pw, "replace", None)
        await svc.restore_backup_archive(legacy, pw, "merge", None)
        async with maker() as db:
            assert (await db.get(Agent, "uno")).permission_policy_id == "p"
            assert await db.get(BoardChannel, "c")
        broken = tmp_path / "broken.zip"
        for change, message in [
            ({"permission_policy_id": "missing"}, "permission_policy_id"),
            ({"permission_policy_ids": ["q", "missing"]}, "Missing chained permission policy"),
        ]:
            with zipfile.ZipFile(path) as source, zipfile.ZipFile(broken, "w") as target:
                for member in source.namelist():
                    data = source.read(member)
                    if member == "database/agents.json":
                        data = json.dumps([{**json.loads(data)[0], **change}]).encode()
                    target.writestr(member, data)
            assert not (await svc.validate_backup_archive(broken, pw)).valid
            with pytest.raises(InstanceBackupError, match=message):
                await svc.restore_backup_archive(broken, pw, "replace", None)
        async with maker() as db:
            assert await db.get(BoardTask, "a")

    async def test_carpetas_del_mismo_nombre_y_combinacion_entre_instancias(self, db_engine, tmp_path):
        maker = async_sessionmaker(db_engine[0], expire_on_commit=False)
        origen = _servicio(maker, tmp_path / "origen")
        ids = ("uno", "dos", "repetido-a", "repetido-b")
        async with maker() as db:
            db.add(Node(id="n", name="local", hostname="localhost"))
            await db.flush()
            for agent_id in ids:
                carpeta = tmp_path / "origen" / agent_id / "comun"
                carpeta.mkdir(parents=True)
                (carpeta / f"{agent_id}.txt").write_text(agent_id)
                db.add(Agent(id=agent_id, name=agent_id, slug=agent_id, node_id="n", workspace_path=str(carpeta)))
            await db.commit()
        path, _, summary = await origen.create_backup_archive(InstanceBackupCreateRequest(passphrase="ensayo-local"))
        assert summary.counts["workspaces"] == len(ids)
        destino = _servicio(maker, tmp_path / "destino")
        await destino.restore_backup_archive(path, "ensayo-local", "replace", None)
        async with maker() as db:
            rutas = {agent_id: (await db.get(Agent, agent_id)).workspace_path for agent_id in ids}
            (await db.get(Agent, "uno")).name = "Renombrado"
            (await db.get(Agent, "dos")).workspace_path = str(tmp_path / "otro-root" / "distinto")
            await db.commit()
        assert len(set(rutas.values())) == len(ids)
        assert all(ruta.startswith(str(tmp_path / "destino")) for ruta in rutas.values())
        for agent_id, ruta in rutas.items():
            assert (Path(ruta) / f"{agent_id}.txt").read_text() == agent_id
        (Path(rutas["uno"]) / "uno.txt").write_text("cambio local")
        with pytest.raises(InstanceBackupError, match="Workspace conflict"):
            await destino.restore_backup_archive(path, "ensayo-local", "merge", None)
        otro = str(tmp_path / "otro-root" / Path(rutas["dos"]).name)
        async with maker() as db:
            (await db.get(Agent, "dos")).workspace_path = otro
            await db.commit()
        await destino.restore_backup_archive(path, "ensayo-local", "merge", None)
        async with maker() as db:
            assert (await db.get(Agent, "uno")).name == "Renombrado"
            assert (await db.get(Agent, "dos")).workspace_path == otro
        assert (Path(rutas["uno"]) / "uno.txt").read_text() == "cambio local"
