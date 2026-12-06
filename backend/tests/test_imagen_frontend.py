from __future__ import annotations

from pathlib import Path

DOCKERFILE = Path(__file__).resolve().parents[2] / "frontend" / "Dockerfile"


def test_la_imagen_del_frontend_no_depende_del_umask_de_quien_instala() -> None:
    lineas = [linea.strip() for linea in DOCKERFILE.read_text().splitlines()]
    compilacion = next(i for i, linea in enumerate(lineas) if "npm run build" in linea)
    copia = next(i for i, linea in enumerate(lineas) if "--from=build" in linea and "/app/dist" in linea)
    assert compilacion < copia
    assert any("chmod -R u=rwX,go=rX dist" in linea for linea in lineas[compilacion:copia])
