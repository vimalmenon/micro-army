import pytest
from config import Settings

HESTIA_URL = "http://hestia.microservices.svc.cluster.local:8000"
HESTIA_KEY = "service-key-123"


def test_defaults_are_optional(monkeypatch):
    monkeypatch.delenv("HESTIA_SVC_URL", raising=False)
    monkeypatch.delenv("HESTIA_API_KEY", raising=False)

    settings = Settings()

    assert settings.hestia_svc_url == ""
    assert settings.hestia_api_key == ""
    assert settings.notifications_enabled is False
    assert settings.dynamo_svc_url
    assert settings.iris_svc_url


def test_reads_env_values(monkeypatch):
    monkeypatch.setenv("HESTIA_SVC_URL", f" {HESTIA_URL} ")
    monkeypatch.setenv("HESTIA_API_KEY", f" {HESTIA_KEY}\t")

    settings = Settings()

    assert settings.hestia_svc_url == HESTIA_URL
    assert settings.hestia_api_key == HESTIA_KEY
    assert settings.notifications_enabled is True


def test_whitespace_env_treated_as_unset(monkeypatch):
    monkeypatch.setenv("HESTIA_SVC_URL", "   ")
    monkeypatch.setenv("HESTIA_API_KEY", "  \t ")

    settings = Settings()

    assert settings.hestia_svc_url == ""
    assert settings.hestia_api_key == ""
    assert settings.notifications_enabled is False


@pytest.mark.parametrize(
    ("url", "key"),
    [(HESTIA_URL, ""), ("", HESTIA_KEY)],
    ids=["only-url", "only-key"],
)
def test_partial_config_disables_notifications(monkeypatch, url, key):
    for name, value in (("HESTIA_SVC_URL", url), ("HESTIA_API_KEY", key)):
        if value:
            monkeypatch.setenv(name, value)
        else:
            monkeypatch.delenv(name, raising=False)

    settings = Settings()

    assert settings.hestia_svc_url == url
    assert settings.hestia_api_key == key
    assert settings.notifications_enabled is False
