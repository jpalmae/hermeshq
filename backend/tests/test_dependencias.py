from __future__ import annotations

import inspect

import fastapi


def test_la_telemetria_de_fastapi_puede_pedir_su_logger_a_opentelemetry() -> None:
    from opentelemetry import _logs

    parametros = inspect.signature(_logs.get_logger).parameters
    por_posicion = [p for p in parametros.values() if p.kind not in (p.KEYWORD_ONLY, p.VAR_KEYWORD)]
    assert len(por_posicion) >= 3, (
        "opentelemetry-api ya no acepta versión y proveedor por posición: revisar el tope en requirements.txt"
    )
    assert "schema_url" in parametros
    assert _logs.get_logger("fastapi", fastapi.__version__, None, schema_url="https://example.invalid") is not None
