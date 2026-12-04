from __future__ import annotations

import re
from pathlib import Path

import yaml

from hermeshq.config import Settings

RAIZ = Path(__file__).resolve().parents[2]
AJUSTES = (
    "concurrency_semaphore",
    "concurrency_interactive_reserve",
    "concurrency_background_max",
    "concurrency_aging_seconds",
    "task_parallel_lanes",
    "board_max_attempts",
    "board_assign_interval_seconds",
    "board_max_assignments_per_tick",
    "agent_token_mode",
)


def _texto(valor) -> str:
    if isinstance(valor, bool):
        return "true" if valor else "false"
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return str(valor)


def _entorno_del_backend() -> dict[str, str]:
    compose = yaml.safe_load((RAIZ / "docker-compose.yml").read_text())
    return compose["services"]["backend"]["environment"]


def _documentado(variable: str) -> str:
    for linea in (RAIZ / ".env.example").read_text().splitlines():
        if linea.startswith(f"{variable}="):
            return linea.split("=", 1)[1].strip()
    raise AssertionError(f"{variable} no está documentado en .env.example")


class TestAjustesDeColaYTableroEnDocker:
    def test_el_backend_recibe_cada_ajuste_con_el_mismo_valor_por_defecto_que_el_codigo(self) -> None:
        entorno = _entorno_del_backend()
        for campo in AJUSTES:
            variable = campo.upper()
            defecto = _texto(Settings.model_fields[campo].default)
            assert entorno.get(variable) == f"${{{variable}:-{defecto}}}", variable

    def test_lo_que_documenta_el_env_de_ejemplo_coincide_con_el_valor_por_defecto(self) -> None:
        for campo in AJUSTES:
            variable = campo.upper()
            assert _documentado(variable) == _texto(Settings.model_fields[campo].default), variable

    def test_la_variable_del_entorno_se_toma_del_mismo_archivo_env(self) -> None:
        for variable, valor in _entorno_del_backend().items():
            if isinstance(valor, str) and variable in {c.upper() for c in AJUSTES}:
                assert re.fullmatch(r"\$\{" + variable + r":-[^}]+\}", valor), variable
