from __future__ import annotations

import asyncio
import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from uuid import uuid4

from hermeshq.config import get_settings
from hermeshq.models.agent import Agent
from hermeshq.services.managed_capabilities import get_managed_integration
from hermeshq.services.managed_integration_config import (
    build_scoped_secret_resolver,
    build_trusted_integration_config,
)


class ManagedIntegrationTestError(RuntimeError):
    pass


async def test_managed_integration(
    agent: Agent,
    integration_slug: str,
    enabled_integration_slugs: list[str],
    resolve_secret,
) -> tuple[bool, str, dict | None]:
    integration = get_managed_integration(integration_slug, enabled_integration_slugs)
    if not integration:
        raise ManagedIntegrationTestError("Managed integration not found")

    trusted_config = build_trusted_integration_config(agent, integration_slug, integration)
    if trusted_config is None:
        raise ManagedIntegrationTestError("Managed integration is not enabled for this agent")
    checked = datetime.now(UTC).isoformat()
    if integration_slug in {"ms365-mail", "ms365-calendar", "ms365-teams", "sharepoint"}:
        return (
            False,
            "Enabled only. Connect and verify the delegated user account in My account.",
            {
                "check": "configuration",
                "checked_at": checked,
                "unverified": True,
            },
        )
    trusted_config["__workspaces_root"] = str(get_settings().workspaces_root)
    scoped_resolve_secret = build_scoped_secret_resolver(integration, trusted_config, resolve_secret)

    module = _load_healthcheck_module(integration)
    if not module:
        raise ManagedIntegrationTestError("No health test is defined for this integration")
    test_connection = getattr(module, "test_connection", None)
    if not callable(test_connection):
        raise ManagedIntegrationTestError("Managed integration healthcheck is missing test_connection()")

    result = test_connection(config=trusted_config, resolve_secret=scoped_resolve_secret)
    if asyncio.iscoroutine(result):
        result = await result
    if not isinstance(result, tuple) or len(result) != 3:
        raise ManagedIntegrationTestError("Managed integration healthcheck returned an invalid result")
    success, message, details = result
    info = dict(details) if isinstance(details, dict) else {}
    info["checked_at"] = checked
    if integration_slug in {"voice-local", "voice-edge"}:
        info["check"] = "dependencies"
        if integration_slug == "voice-local" and success and trusted_config.get("tts_enabled", "true") == "true":
            from hermeshq.services.voice import DEFAULT_PIPER_VOICE, piper_model

            try:
                model = piper_model(trusted_config.get("tts_voice") or DEFAULT_PIPER_VOICE)
            except ValueError as exc:
                return False, str(exc), info
            if not model.is_file() or not model.with_suffix(".onnx.json").is_file():
                return False, "Piper voice not installed. Install it and play a sample.", info
    elif str(message) == "Draft integration scaffold is reachable.":
        return False, "Example only: implement the connection test.", {"check": "scaffold", "checked_at": checked}
    elif integration_slug in {"google-drive", "gamma-app"}:
        info.setdefault("check", "provider")
    else:
        info.setdefault("check", "package")
    return bool(success), str(message), info


def _load_healthcheck_module(integration: dict) -> ModuleType | None:
    package_root = integration.get("package_root")
    if not package_root:
        return None
    relative_path = str(integration.get("healthcheck_path") or "healthcheck.py").strip()
    if not relative_path:
        return None
    module_path = Path(package_root) / relative_path
    if not module_path.exists():
        return None

    spec = importlib.util.spec_from_file_location(
        f"hermeshq_integration_health_{integration['slug']}_{uuid4().hex}",
        module_path,
    )
    if not spec or not spec.loader:
        raise ManagedIntegrationTestError("Could not load managed integration healthcheck")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
