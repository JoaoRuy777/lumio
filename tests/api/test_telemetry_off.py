"""A telemetria nativa do FastAPI fica desligada mesmo com OpenTelemetry configurado
(o runtime da Vercel configura, com uma versão incompatível: toda requisição dava 500)."""

from lumio_api.main import create_app


def test_telemetria_nativa_desligada_mesmo_com_provedores_configurados(monkeypatch):
    from opentelemetry import _logs, metrics, trace
    from fastapi.telemetry import _asgi

    monkeypatch.setattr(_asgi, "_unconfigured", lambda provider: False)   # "provedores configurados"
    app = create_app()
    assert not app._native_telemetry.enabled()
    assert trace and metrics and _logs
