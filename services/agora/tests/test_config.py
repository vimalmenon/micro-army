import asyncio

from config import Settings
from pydantic import BaseModel


def test_settings_defaults_and_pydantic_model(monkeypatch):
    monkeypatch.delenv("SERVICE_PORT", raising=False)
    monkeypatch.delenv("UPSTREAMS_PATH", raising=False)

    instance = Settings()

    assert isinstance(instance, BaseModel)
    assert instance.service_port == 8000
    assert instance.upstreams_path == "/app/src/upstreams.yaml"


def test_service_port_env_override(monkeypatch):
    monkeypatch.setenv("SERVICE_PORT", "9091")
    assert Settings().service_port == 9091

    monkeypatch.delenv("SERVICE_PORT")
    assert Settings().service_port == 8000


def test_upstream_svc_url_defaults_and_env_overrides(monkeypatch):
    monkeypatch.delenv("CLIO_SVC_URL", raising=False)
    monkeypatch.delenv("GRAFANA_SVC_URL", raising=False)
    monkeypatch.delenv("GITHUB_SVC_URL", raising=False)

    defaults = Settings()
    assert defaults.clio_svc_url == "http://clio.microservices.svc.cluster.local:8000"
    assert (
        defaults.grafana_svc_url
        == "http://prometheus-grafana.monitoring.svc.cluster.local"
    )
    assert defaults.github_svc_url == "https://api.github.com"

    monkeypatch.setenv("CLIO_SVC_URL", "http://clio.override:9000")
    monkeypatch.setenv("GRAFANA_SVC_URL", "http://grafana.override:3000")
    monkeypatch.setenv("GITHUB_SVC_URL", "https://github.override")

    overridden = Settings()
    assert overridden.clio_svc_url == "http://clio.override:9000"
    assert overridden.grafana_svc_url == "http://grafana.override:3000"
    assert overridden.github_svc_url == "https://github.override"
    assert {"clio_svc_url", "grafana_svc_url", "github_svc_url"} <= {
        name for name in Settings.model_fields if name.endswith("_svc_url")
    }


def test_existing_env_driven_fields_preserved(monkeypatch):
    monkeypatch.setenv("UPSTREAMS_PATH", "/tmp/custom-upstreams.yaml")
    monkeypatch.setenv("COGNITO_USER_POOL_ID", "pool-1")
    monkeypatch.setenv("COGNITO_APP_CLIENT_ID", "client-1")
    monkeypatch.setenv("COGNITO_REGION", "eu-west-1")
    monkeypatch.setenv("COGNITO_ADMIN_GROUP_NAME", "AdminX")
    monkeypatch.setenv("COGNITO_CLIENT_VALUE", "client-secret-value")

    instance = Settings()
    assert instance.upstreams_path == "/tmp/custom-upstreams.yaml"
    assert instance.cognito_user_pool_id == "pool-1"
    assert instance.cognito_app_client_id == "client-1"
    assert instance.cognito_region == "eu-west-1"
    assert instance.cognito_admin_group_name == "AdminX"
    assert instance.cognito_client_value == "client-secret-value"

    result = repr(instance)
    assert "client-secret-value" not in result
    assert "cognito_client_value=<redacted>" in result
    assert "service_port" in result
    assert "upstreams_path" in result


def test_async_env_reader_works_with_bare_asyncio_run(monkeypatch):
    async def _read_port():
        return Settings().service_port

    monkeypatch.setenv("SERVICE_PORT", "8123")
    assert asyncio.run(_read_port()) == 8123
