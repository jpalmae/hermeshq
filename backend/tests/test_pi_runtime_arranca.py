from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

PI_RUNTIME = Path(__file__).resolve().parents[1] / "hermeshq" / "assets" / "pi-runtime"


class TestPiRuntime:
    def test_el_runtime_de_pi_carga_en_node(self) -> None:
        node = shutil.which("node")
        if node is None or not (PI_RUNTIME / "node_modules" / "@earendil-works").is_dir():
            pytest.skip("hace falta node con las dependencias de pi-runtime instaladas")
        resultado = subprocess.run(
            [node, "--input-type=module", "-e", "await import('@earendil-works/pi-coding-agent')"],
            cwd=PI_RUNTIME,
            capture_output=True,
            text=True,
            timeout=180,
        )
        assert resultado.returncode == 0, f"el runtime de Pi no carga:\n{resultado.stderr[-1500:]}"

    def test_las_dependencias_instaladas_son_las_del_lockfile(self) -> None:
        instalado = PI_RUNTIME / "node_modules" / ".package-lock.json"
        if not instalado.is_file():
            pytest.skip("las dependencias de pi-runtime no están instaladas")
        esperado = json.loads((PI_RUNTIME / "package-lock.json").read_text())["packages"]
        actual = json.loads(instalado.read_text())["packages"]
        distintas = sorted(
            f"{nombre}: lockfile={esperado[nombre].get('version')} instalado={datos.get('version')}"
            for nombre, datos in actual.items()
            if nombre in esperado and esperado[nombre].get("version") != datos.get("version")
        )
        assert distintas == [], f"node_modules no coincide con package-lock.json: {distintas}"
