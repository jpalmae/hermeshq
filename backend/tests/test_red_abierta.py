from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from hermeshq.models.permission_policy import PermissionPolicy
from hermeshq.runtime_runner import NetworkPolicy, _egress_layout, _isolated_environment, build_egress_container_command
from hermeshq.schemas.permission_policy import PermissionPolicyCreate, PermissionPolicyUpdate
from hermeshq.services.egress_allowlist import normalizar_dominios_de_lista
from hermeshq.services.egress_policy import (
    asegurar_hosts_del_modelo,
    herramienta_cargada,
    permisos_efectivos,
    politica_de_red,
)
from hermeshq.services.permission_enforcer import PermissionEnforcer

RAIZ = Path(__file__).resolve().parents[1] / "runtime-egress"
PUGET = "https://puget.sixmanager.io/v1"


def politica(**reglas) -> PermissionPolicy:
    return PermissionPolicy(
        id="p",
        name="P",
        tool_rules={},
        path_rules={},
        command_rules={},
        network_rules=reglas,
        approval_rules={},
    )


class Agente:
    def __init__(self, perfil="technical", habilitados=None, deshabilitados=None) -> None:
        self.runtime_profile = perfil
        self.enabled_toolsets = habilitados
        self.disabled_toolsets = deshabilitados or []


class TestPoliticaDeRed:
    @pytest.mark.parametrize("perfil", ["standard", "technical", "security", "cloud-tenant", None])
    def test_sin_politica_todo_perfil_queda_en_la_lista_de_la_instalacion(self, perfil) -> None:
        assert politica_de_red(None) is None

    def test_politica_abierta_devuelve_sus_dominios_denegados(self) -> None:
        assert politica_de_red(politica(deny_all=False, deny_domains=[".example.com", "otro.com"])) == {
            "deny_all": False,
            "deny_domains": [".example.com", "otro.com"],
        }

    def test_politica_cerrada_devuelve_sus_dominios_permitidos(self) -> None:
        assert politica_de_red(politica(deny_all=True, allow_domains=["*.openai.com"])) == {
            "deny_all": True,
            "allow_domains": [".openai.com"],
        }

    def test_el_modelo_se_incluye_salvo_denegacion_explicita(self) -> None:
        cerrada = asegurar_hosts_del_modelo(
            politica_de_red(politica(deny_all=True, allow_domains=[".example.com"])), [PUGET]
        )
        assert cerrada is not None and "puget.sixmanager.io" in cerrada["allow_domains"]
        abierta = asegurar_hosts_del_modelo(
            politica_de_red(politica(deny_all=False, deny_domains=["puget.sixmanager.io", ".otro.com"])),
            [PUGET],
        )
        assert abierta is not None and abierta["deny_domains"] == ["puget.sixmanager.io", ".otro.com"]

    def test_sin_politica_no_hay_nada_que_ajustar(self) -> None:
        assert asegurar_hosts_del_modelo(None, [PUGET]) is None


class TestEsquemaYFusion:
    def test_las_listas_se_normalizan(self) -> None:
        reglas = PermissionPolicyCreate(
            name="x", network_rules={"deny_all": False, "deny_domains": ["*.Example.COM.", "otro.com", "otro.com"]}
        ).network_rules
        assert reglas == {"deny_all": False, "deny_domains": [".example.com", "otro.com"]}

    @pytest.mark.parametrize("mala", [["http://x.com"], ["con espacio.com"], ["example"], "example.com"])
    def test_lo_que_no_es_un_dominio_se_rechaza(self, mala) -> None:
        with pytest.raises(ValidationError):
            PermissionPolicyUpdate(network_rules={"deny_domains": mala})

    def test_politicas_encadenadas_unen_los_dominios_denegados(self) -> None:
        fusionada = PermissionEnforcer(None)._merge_policies(
            [
                politica(deny_all=False, deny_domains=[".uno.com"]),
                politica(deny_all=False, deny_domains=[".dos.com", ".uno.com"]),
            ]
        )
        assert fusionada is not None
        assert sorted(fusionada.network_rules["deny_domains"]) == [".dos.com", ".uno.com"]
        assert fusionada.network_rules["deny_all"] is False

    def test_una_sola_politica_cerrada_manda_sobre_las_abiertas(self) -> None:
        fusionada = PermissionEnforcer(None)._merge_policies(
            [politica(deny_all=False), politica(deny_all=True, allow_domains=[".uno.com"])]
        )
        assert fusionada is not None and fusionada.network_rules["deny_all"] is True


class TestListaDeLaInstalacion:
    def test_normaliza_y_respeta_el_punto_inicial(self) -> None:
        assert normalizar_dominios_de_lista([".TechCrunch.com.", "ejemplo.com", "*.hf.co", "ejemplo.com"]) == [
            ".techcrunch.com",
            "ejemplo.com",
            ".hf.co",
        ]

    def test_rechaza_el_dominio_con_y_sin_punto(self) -> None:
        with pytest.raises(ValueError, match="punto inicial"):
            normalizar_dominios_de_lista(["techcrunch.com", ".techcrunch.com"])

    @pytest.mark.parametrize("mala", [["techcrunch.com:443"], ["https://a.com"], ["a"], "a.com"])
    def test_rechaza_lo_que_el_proxy_no_cargaria(self, mala) -> None:
        with pytest.raises(ValueError):
            normalizar_dominios_de_lista(mala)


class TestRunner:
    def test_sin_politica_se_usa_el_proxy_compartido(self) -> None:
        assert _egress_layout(None) == (True, False)

    def test_politica_cerrada_con_dominios_usa_un_proxy_privado(self) -> None:
        assert _egress_layout(NetworkPolicy(deny_all=True, allow_domains=[".a.com"])) == (False, False)

    def test_politica_abierta_usa_un_proxy_privado_abierto(self) -> None:
        assert _egress_layout(NetworkPolicy(deny_all=False, deny_domains=[".a.com"])) == (False, True)

    def test_la_politica_valida_los_dominios_denegados(self) -> None:
        assert NetworkPolicy(deny_domains=[".a.com"]).deny_domains == [".a.com"]
        with pytest.raises(ValidationError):
            NetworkPolicy(deny_domains=["http://a.com"])

    def test_el_proxy_privado_recibe_el_modo_y_la_lista(self) -> None:
        comando = build_egress_container_command("hq-egress-1", "hq-net-1", [], [".example.com"], True)
        assert "RUNTIME_EGRESS_MODE=open" in comando
        assert "RUNTIME_EGRESS_DENYLIST=.example.com" in comando
        cerrado = build_egress_container_command("hq-egress-1", "hq-net-1", [".a.com"], [".b.com"])
        assert "RUNTIME_EGRESS_MODE=open" not in cerrado
        assert "RUNTIME_EGRESS_DENYLIST=.b.com" in cerrado

    def test_red_abierta_mantiene_la_ruta_por_el_proxy(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("RUNTIME_EGRESS_PROXY_URL", "http://runtime-egress:3128")
        from uuid import uuid4

        from hermeshq.runtime_runner import RuntimeEnvironmentRequest

        entorno = _isolated_environment(
            RuntimeEnvironmentRequest(agent_id=uuid4(), network_policy={"deny_all": False, "deny_domains": []})
        )
        assert entorno["HTTPS_PROXY"] == "http://runtime-egress:3128"


class TestLoQueVeElAgente:
    def test_un_agente_tipo_boss_no_carga_terminal(self) -> None:
        agente = Agente(habilitados=["safe", "browser", "file", "code_execution"])
        assert herramienta_cargada(agente, "terminal") is False
        assert herramienta_cargada(agente, "bash") is False
        assert herramienta_cargada(agente, "read") is True
        assert herramienta_cargada(agente, "desconocida") is None

    def test_acceso_completo_carga_todo_salvo_lo_desactivado(self) -> None:
        assert herramienta_cargada(Agente(), "terminal") is True
        assert herramienta_cargada(Agente(deshabilitados=["terminal"]), "terminal") is False

    def test_el_resultado_efectivo_explica_la_red_y_su_origen(self) -> None:
        agente = Agente(habilitados=["safe"])
        sin_politica = permisos_efectivos(agente, None)["network"]
        assert sin_politica == {
            "mode": "installation",
            "allow_domains": [],
            "deny_domains": [],
            "source": "installation",
        }
        assert permisos_efectivos(Agente(perfil="technical"), None)["network"]["mode"] == "installation"
        cerrada = permisos_efectivos(agente, politica(deny_all=True, allow_domains=[".a.com"]))
        assert cerrada["network"] == {
            "mode": "closed",
            "allow_domains": [".a.com"],
            "deny_domains": [],
            "source": "policy:P",
        }
        abierta = permisos_efectivos(agente, politica(deny_all=False, deny_domains=[".b.com"]))
        assert abierta["network"] == {
            "mode": "open",
            "allow_domains": [],
            "deny_domains": [".b.com"],
            "source": "policy:P",
        }
        assert cerrada["full_access"] is False and permisos_efectivos(Agente(), None)["full_access"] is True


class TestProxy:
    def test_la_configuracion_cerrada_deniega_antes_de_permitir(self) -> None:
        conf = (RAIZ / "squid.conf").read_text()
        assert conf.index("http_access deny local_targets") < conf.index("http_access deny denied_domains")
        assert conf.index("http_access deny denied_domains") < conf.index("http_access allow allowed_domains")

    def test_la_configuracion_abierta_sigue_cerrando_lo_local_y_lo_denegado(self) -> None:
        conf = (RAIZ / "squid-open.conf").read_text()
        assert "http_access allow all" in conf
        assert "http_access deny all" not in conf
        for regla in (
            "http_access deny !Safe_ports",
            "http_access deny CONNECT !SSL_ports",
            "http_access deny local_targets",
            "http_access deny denied_domains",
        ):
            assert conf.index(regla) < conf.index("http_access allow all")

    def test_la_imagen_lleva_ambas_configuraciones(self) -> None:
        dockerfile = (RAIZ / "Dockerfile").read_text()
        assert "squid-open.conf /etc/squid/squid-open.conf" in dockerfile


class TestArranqueDelProxy:
    def _instalar(self, tmp_path: Path) -> tuple[str, Path]:
        sh = shutil.which("sh")
        if sh is None:
            pytest.skip("hace falta sh")
        guion = tmp_path / "entrypoint.sh"
        texto = (RAIZ / "entrypoint.sh").read_text().replace("/tmp/", f"{tmp_path}/")
        texto = texto.replace("exec squid -N -f ", "elegir ")
        guion.write_text(texto.replace("#!/bin/sh\n", '#!/bin/sh\nelegir() { echo "config=$1"; exit 0; }\n', 1))
        return sh, guion

    def _correr(self, sh: str, guion: Path, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sh, str(guion)], env={**os.environ, **env}, capture_output=True, text=True, check=False)

    def test_modo_lista_de_permitidos(self, tmp_path: Path) -> None:
        sh, guion = self._instalar(tmp_path)
        resultado = self._correr(sh, guion, RUNTIME_EGRESS_ALLOWLIST=".a.com,.B.com", RUNTIME_EGRESS_DENYLIST=".c.com")
        assert resultado.returncode == 0 and resultado.stdout.strip() == "config=/etc/squid/squid.conf"
        assert (tmp_path / "allowed_domains").read_text().splitlines() == [".a.com", ".b.com"]
        assert (tmp_path / "denied_domains").read_text().splitlines() == [".c.com"]

    def test_modo_abierto_admite_no_llevar_listas(self, tmp_path: Path) -> None:
        sh, guion = self._instalar(tmp_path)
        resultado = self._correr(sh, guion, RUNTIME_EGRESS_MODE="open")
        assert resultado.returncode == 0 and resultado.stdout.strip() == "config=/etc/squid/squid-open.conf"
        assert (tmp_path / "denied_domains").read_text().splitlines() == [".invalid"]

    def test_modo_invalido_o_dominio_invalido_no_arrancan(self, tmp_path: Path) -> None:
        sh, guion = self._instalar(tmp_path)
        assert self._correr(sh, guion, RUNTIME_EGRESS_MODE="otro").returncode == 1
        assert self._correr(sh, guion, RUNTIME_EGRESS_ALLOWLIST="dominio_malo").returncode == 1
        assert (
            self._correr(sh, guion, RUNTIME_EGRESS_MODE="open", RUNTIME_EGRESS_DENYLIST="https://a.com").returncode == 1
        )

    def test_sin_lista_en_modo_permitidos_no_arranca(self, tmp_path: Path) -> None:
        sh, guion = self._instalar(tmp_path)
        assert self._correr(sh, guion).returncode == 1


class AgenteConModelo(Agente):
    runtime_profile = "technical"

    def __init__(self) -> None:
        self.enabled_toolsets = []
        self.disabled_toolsets = []
        self.base_url = "https://puget.sixmanager.io/v1"
        self.fallback_base_url = None


class TestLoQueVeElAgenteConModelo:
    def test_la_red_cerrada_incluye_el_propio_modelo_como_en_el_runtime(self) -> None:
        red = permisos_efectivos(AgenteConModelo(), politica(deny_all=True, allow_domains=[".a.com"]))["network"]
        assert red["allow_domains"] == [".a.com", "puget.sixmanager.io"]

    def test_la_red_abierta_advierte_del_bloqueo_explicito_del_modelo(self) -> None:
        for rule in ["puget.sixmanager.io", ".sixmanager.io"]:
            result = permisos_efectivos(AgenteConModelo(), politica(deny_all=False, deny_domains=[rule]))
            assert result["network"]["deny_domains"] == [rule]
            assert result["blocked_model_hosts"] == ["puget.sixmanager.io"]


class TestFalloDelMotor:
    def test_el_runner_propaga_el_fallo_que_reporta_hermes_y_nada_mas(self) -> None:
        from hermeshq.scripts.hermes_task_runner import _engine_failure, build_result_payload

        agotado = {"failed": True, "error": "429 Too Many Requests", "failure_reason": "rate_limited"}
        assert _engine_failure(agotado) == {"error": "429 Too Many Requests", "reason": "rate_limited"}
        assert (
            _engine_failure({"completed": True, "final_response": "SONDA https://example.org/ ERROR HTTPError 403"})
            is None
        )
        assert _engine_failure({"completed": False, "error": "Response truncated due to output length limit"}) is None
        esperado = {"error": "429 Too Many Requests", "reason": "rate_limited"}
        assert build_result_payload(agotado, "texto", [], [])["engine_failure"] == esperado
        assert build_result_payload({"api_calls": 0}, "texto", [], [])["engine_failure"] is None
