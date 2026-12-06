from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

from hermeshq.services.hermes_installation.manager import HermesInstallationManager
from hermeshq.services.hermes_runtime import toolsets_efectivos_para_el_runtime
from hermeshq.services.runtime_profiles import (
    BUILTIN_RUNTIME_PROFILES,
    STANDARD_ENABLED_TOOLSETS,
    perfil_de_acceso_completo,
)

PLUGINS_ESTANDAR = [s for s in STANDARD_ENABLED_TOOLSETS if s.startswith("hermeshq_")]


def _config(perfil, habilitados, deshabilitados=()):
    manager = HermesInstallationManager.__new__(HermesInstallationManager)
    manager.secret_vault = None
    agent = SimpleNamespace(
        runtime_profile=perfil,
        model="qwen3.8-27b",
        max_iterations=30,
        auxiliary_models=None,
        enabled_toolsets=list(habilitados),
        disabled_toolsets=list(deshabilitados),
        thinking_mode="off",
        base_url="",
    )
    selection = SimpleNamespace(source="bundled", detected_version="0.13.0", effective_version="0.13.0", release_tag="")
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        instalados = [
            "hermeshq_pdf",
            "hermeshq_docx",
            "hermeshq_xlsx",
            "hermeshq_board",
            "hermeshq_guard",
            "hermeshq_schedule",
        ]
        for nombre in instalados:
            (home / "plugins" / nombre).mkdir(parents=True)
        with (
            patch.object(manager, "_model_provider_for_agent", return_value="custom"),
            patch.object(manager, "_effective_provider_base_url", return_value="https://llm.example/v1"),
            patch.object(manager, "_uses_custom_openai_provider", return_value=False),
            patch.object(manager, "_voice_runtime_overrides", return_value={}),
            patch.object(manager, "_interaction_runtime_overrides", return_value={}),
            patch(
                "hermeshq.services.hermes_installation.manager.get_settings",
                return_value=SimpleNamespace(
                    model_context_length=0,
                    agent_memory_char_limit=3000,
                    user_memory_char_limit=1800,
                    compression_threshold=0.75,
                    compression_target_ratio=0.50,
                ),
            ),
        ):
            manager._write_config(
                agent,
                home,
                "prompt",
                [],
                None,
                selection,
                resolved_aux_api_keys={"__main__": "main-key"},
                effective_model="qwen3.8-27b",
                effective_base_url="https://llm.example/v1",
            )
        return set(
            (yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8")).get("plugins") or {}).get("enabled")
            or []
        )


class TestPerfilesDeAccesoCompleto(unittest.TestCase):
    def test_solo_technical_y_security_no_tienen_toolsets_por_defecto(self):
        self.assertEqual(
            {p["slug"]: perfil_de_acceso_completo(p["slug"]) for p in BUILTIN_RUNTIME_PROFILES},
            {"standard": False, "technical": True, "cloud-tenant": False, "security": True},
        )
        self.assertFalse(perfil_de_acceso_completo(None))

    def test_entrar_en_un_canal_no_le_quita_las_herramientas(self):
        for perfil in ("technical", "security"):
            with self.subTest(perfil=perfil):
                habilitados, _ = toolsets_efectivos_para_el_runtime(perfil, ["hermeshq_board"], [])
                self.assertEqual(habilitados, [])

    def test_una_lista_explicita_de_herramientas_sigue_siendo_una_restriccion(self):
        habilitados, _ = toolsets_efectivos_para_el_runtime("technical", ["terminal", "hermeshq_board"], [])
        self.assertEqual(habilitados, ["terminal", "hermeshq_board"])

    def test_los_demas_perfiles_no_cambian(self):
        self.assertEqual(toolsets_efectivos_para_el_runtime("technical", [], [])[0], [])
        self.assertEqual(toolsets_efectivos_para_el_runtime("technical", [], ["browser"]), ([], ["browser"]))
        estandar, _ = toolsets_efectivos_para_el_runtime("standard", ["hermeshq_board"], [])
        self.assertEqual(estandar, [*STANDARD_ENABLED_TOOLSETS, "hermeshq_board"])
        nube, _ = toolsets_efectivos_para_el_runtime("cloud-tenant", [], [])
        perfil = next(p for p in BUILTIN_RUNTIME_PROFILES if p["slug"] == "cloud-tenant")
        self.assertEqual(nube, perfil["defaults"]["enabled_toolsets"])


class TestPluginsPorDefectoEnConfig(unittest.TestCase):
    def test_un_agente_de_acceso_completo_recibe_los_plugins_estandar_y_no_el_del_tablero(self):
        for perfil in ("technical", "security"):
            with self.subTest(perfil=perfil):
                self.assertEqual(
                    _config(perfil, []),
                    {"hermeshq_pdf", "hermeshq_docx", "hermeshq_xlsx", "hermeshq_guard"},
                )

    def test_miembro_de_un_canal_conserva_el_plugin_del_tablero(self):
        activados = _config("technical", ["hermeshq_board"])
        self.assertEqual(
            activados, {"hermeshq_pdf", "hermeshq_docx", "hermeshq_xlsx", "hermeshq_guard", "hermeshq_board"}
        )

    def test_un_plugin_deshabilitado_no_se_activa(self):
        self.assertNotIn("hermeshq_pdf", _config("technical", [], ["hermeshq_pdf"]))

    def test_el_perfil_estandar_solo_activa_lo_que_tiene_en_su_lista(self):
        self.assertEqual(_config("standard", ["hermeshq_pdf"]), {"hermeshq_pdf", "hermeshq_guard"})
        self.assertNotIn("hermeshq_board", _config("standard", PLUGINS_ESTANDAR))


if __name__ == "__main__":
    unittest.main()
