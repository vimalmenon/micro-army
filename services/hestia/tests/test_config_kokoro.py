import os

from config import Settings


def test_kokoro_svc_url_default(monkeypatch):
    monkeypatch.delenv("KOKORO_SVC_URL", raising=False)

    url = Settings().kokoro_svc_url

    assert url == "http://kokoro.microservices.svc.cluster.local:8880"
    assert url.startswith("http://")


def test_kokoro_svc_url_override(monkeypatch):
    monkeypatch.setenv("KOKORO_SVC_URL", "https://kokoro.internal:9999")

    assert Settings().kokoro_svc_url == "https://kokoro.internal:9999"


def test_existing_service_url_defaults(monkeypatch):
    for service in ("RAG", "DYNAMO", "PYTHIA", "ATHENA", "CLIO"):
        monkeypatch.delenv(f"{service}_SVC_URL", raising=False)

    settings = Settings()

    assert settings.rag_svc_url == "http://rag-orchestrator.microservices.svc.cluster.local:8000"
    assert settings.dynamo_svc_url == "http://clio.microservices.svc.cluster.local:8000"
    assert settings.pythia_svc_url == "http://pythia.microservices.svc.cluster.local:8000"
    assert settings.athena_svc_url == "http://athena.microservices.svc.cluster.local:8000"
    assert settings.clio_svc_url == "http://clio.microservices.svc.cluster.local:8000"


def test_settings_constructs_without_environment(monkeypatch):
    with monkeypatch.context() as env:
        for name in tuple(os.environ):
            env.delenv(name)

        assert isinstance(Settings(), Settings)
