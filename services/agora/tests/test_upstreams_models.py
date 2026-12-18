import pytest
from pydantic import ValidationError

from upstreams_models import AuthMode, Upstream, UpstreamConfig, build_upstream_config


def test_build_upstream_config_round_trips_valid_entry():
    raw = {
        "upstreams": [
            {
                "name": "example",
                "base_url": "https://api.example.com",
                "auth_mode": "bearer",
                "secret_ref": "example/token",
                "timeout": 5.5,
                "cache_ttl": 60,
                "rate_limit": {"requests_per_minute": 120, "burst": 20},
            }
        ]
    }

    config = build_upstream_config(raw)

    assert isinstance(config, UpstreamConfig)
    assert len(config.upstreams) == 1
    assert isinstance(config.upstreams[0], Upstream)
    assert config.upstreams[0].auth_mode is AuthMode.bearer
    assert config.model_dump(mode="json") == raw


def test_upstream_rejects_unknown_key():
    with pytest.raises(ValidationError, match="unexpected"):
        Upstream(name="example", base_url="https://api.example.com", unexpected=True)


def test_upstream_rejects_non_http_scheme():
    with pytest.raises(ValidationError, match="scheme"):
        Upstream(name="example", base_url="ftp://host")


def test_upstream_rejects_url_without_host():
    with pytest.raises(ValidationError, match="host"):
        Upstream(name="example", base_url="http://")


def test_upstream_rejects_unknown_auth_mode():
    with pytest.raises(ValidationError, match="auth_mode"):
        Upstream.model_validate(
            {
                "name": "example",
                "base_url": "https://api.example.com",
                "auth_mode": "ldap",
            }
        )


def test_upstream_rejects_nonpositive_timeout():
    with pytest.raises(ValidationError, match="timeout"):
        Upstream(name="example", base_url="https://api.example.com", timeout=0)


def test_upstream_rejects_negative_cache_ttl():
    with pytest.raises(ValidationError, match="cache_ttl"):
        Upstream(name="example", base_url="https://api.example.com", cache_ttl=-1)


def test_upstream_rejects_out_of_bounds_rate_limit():
    with pytest.raises(ValidationError, match="requests_per_minute"):
        Upstream.model_validate(
            {
                "name": "example",
                "base_url": "https://api.example.com",
                "rate_limit": {"requests_per_minute": 0},
            }
        )
