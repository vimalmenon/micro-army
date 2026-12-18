import os

import pytest
import yaml
from pydantic import ValidationError

from rate_limit_models import RateLimitConfig, TokenRateLimit, UpstreamRateLimit


def test_build_rate_limit_config_from_upstreams_yaml():
    path = os.path.join(os.path.dirname(__file__), "..", "src", "upstreams.yaml")
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)

    config = RateLimitConfig.build(data["rate_limits"])

    assert config.per_token
    assert len(config.per_upstream) >= 2
    assert isinstance(config.per_token[0].requests_per_minute, int)
    assert config.per_token[0].burst == data["rate_limits"]["per_token"][0]["burst"]
    assert config.per_token[0].scope == "token"
    assert isinstance(config.per_upstream[0].upstream, str)
    assert isinstance(config.per_upstream[0].timeout_seconds, float)


def test_rate_limit_models_use_defaults():
    token = TokenRateLimit(requests_per_minute=60)
    upstream = UpstreamRateLimit(upstream="clio", requests_per_minute=120)

    assert token.requests_per_minute == 60
    assert token.burst == 0
    assert token.scope == "token"
    assert upstream.upstream == "clio"
    assert upstream.requests_per_minute == 120
    assert upstream.burst == 0
    assert upstream.timeout_seconds == 15.0


def test_build_rate_limit_config_rejects_non_integer_request_limit():
    with pytest.raises(ValidationError, match="requests_per_minute"):
        RateLimitConfig.build({"per_token": [{"requests_per_minute": "invalid"}]})
