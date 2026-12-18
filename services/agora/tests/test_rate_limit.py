import asyncio
import logging
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from rate_limit import RateLimiter, RateLimitExceeded, build_rate_limiter
from rate_limit_models import RateLimitConfig


def test_build_rate_limiter_parses_upstreams_yaml(caplog):
    path = Path(__file__).resolve().parents[1] / "src" / "upstreams.yaml"
    with caplog.at_level(logging.INFO, logger="agora.rate_limit"):
        limiter = asyncio.run(build_rate_limiter(str(path)))

    assert limiter.disabled is False
    assert limiter._token_limit.requests_per_minute == 60
    assert limiter._token_limit.burst == 10
    assert limiter._upstream_limits["clio"].requests_per_minute == 120
    assert limiter._upstream_limits["grafana"].requests_per_minute == 120
    assert (
        "agora.rate_limit",
        logging.INFO,
        "rate limits loaded: per_token=1 per_upstream=2",
    ) in caplog.record_tuples
    assert "clio" not in caplog.text
    assert "grafana" not in caplog.text


def test_per_token_limit_enforced(caplog):
    limiter = RateLimiter(
        RateLimitConfig.build({"per_token": [{"requests_per_minute": 2, "burst": 0}]})
    )

    with caplog.at_level(logging.DEBUG, logger="agora.rate_limit"):
        asyncio.run(limiter.check("tok-secret", "clio"))
        asyncio.run(limiter.check("tok-secret", "clio"))
        with pytest.raises(RateLimitExceeded, match="^rate limit exceeded$") as exc:
            asyncio.run(limiter.check("tok-secret", "clio"))

        assert exc.value.retry_after > 0
        asyncio.run(limiter.check("tok-other", "clio"))

    assert "tok-secret" not in caplog.text


def test_per_upstream_limit_enforced():
    limiter = RateLimiter(
        RateLimitConfig.build(
            {
                "per_upstream": [
                    {"upstream": "clio", "requests_per_minute": 2, "burst": 0},
                    {"upstream": "grafana", "requests_per_minute": 60},
                ]
            }
        )
    )

    asyncio.run(limiter.check("tok-one", "clio"))
    asyncio.run(limiter.check("tok-two", "clio"))
    with pytest.raises(RateLimitExceeded):
        asyncio.run(limiter.check("tok-three", "clio"))
    asyncio.run(limiter.check("tok-three", "grafana"))


def test_per_token_and_per_upstream_both_checked():
    limiter = RateLimiter(
        RateLimitConfig.build(
            {
                "per_token": [{"requests_per_minute": 2}],
                "per_upstream": [{"upstream": "clio", "requests_per_minute": 2}],
            }
        )
    )

    assert limiter.disabled is False
    asyncio.run(limiter.check("tok-one", "clio"))
    asyncio.run(limiter.check("tok-one", "clio"))
    with pytest.raises(RateLimitExceeded):
        asyncio.run(limiter.check("tok-one", "clio"))
    with pytest.raises(RateLimitExceeded):
        asyncio.run(limiter.check("tok-one", "grafana"))
    with pytest.raises(RateLimitExceeded):
        asyncio.run(limiter.check("tok-two", "clio"))


def test_fail_soft_config_load_uses_asyncmock(caplog):
    with patch(
        "rate_limit.asyncio.to_thread", AsyncMock(side_effect=RuntimeError("boom"))
    ) as to_thread:
        limiter = asyncio.run(build_rate_limiter("/nonexistent/upstreams.yaml"))

    to_thread.assert_awaited_once()
    assert limiter.disabled is True
    assert asyncio.run(limiter.check("tok-secret", "clio")) is None
    assert (
        "agora.rate_limit",
        logging.ERROR,
        "rate limit config load failed; limiter disabled: RuntimeError",
    ) in caplog.record_tuples
    assert "tok-secret" not in caplog.text


def test_build_rate_limiter_fails_soft_on_missing_file(tmp_path, caplog):
    limiter = asyncio.run(build_rate_limiter(str(tmp_path / "upstreams.yaml")))

    assert limiter.disabled is True
    assert (
        "agora.rate_limit",
        logging.ERROR,
        "rate limit config load failed; limiter disabled: FileNotFoundError",
    ) in caplog.record_tuples
