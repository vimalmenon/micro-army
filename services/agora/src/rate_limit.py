import asyncio
import logging
import os
import time

import yaml

from rate_limit_models import RateLimitConfig

logger = logging.getLogger("agora.rate_limit")


class RateLimitExceeded(Exception):
    def __init__(self, retry_after: float):
        super().__init__("rate limit exceeded")
        self.retry_after = retry_after


class RateLimiter:
    def __init__(self, config: RateLimitConfig | None, *, disabled: bool = False):
        self._disabled = disabled
        self._token_limit = config.per_token[0] if config and config.per_token else None
        self._upstream_limits = (
            {u.upstream: u for u in config.per_upstream} if config else {}
        )
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = asyncio.Lock()

    @property
    def disabled(self) -> bool:
        return self._disabled

    async def check(self, token: str, upstream: str) -> None:
        if self.disabled:
            return
        async with self._lock:
            for key, limit in (
                (f"token:{token}", self._token_limit),
                (f"upstream:{upstream}", self._upstream_limits.get(upstream)),
            ):
                if limit is None:
                    continue
                capacity = max(
                    1, limit.burst if limit.burst > 0 else limit.requests_per_minute
                )
                rate = limit.requests_per_minute / 60.0
                now = time.monotonic()
                bucket = self._buckets.get(key)
                tokens = capacity
                if bucket is not None:
                    old_tokens, old_ts = bucket
                    tokens = min(capacity, old_tokens + (now - old_ts) * rate)
                if tokens < 1:
                    raise RateLimitExceeded((1 - tokens) / rate if rate > 0 else 60.0)
                self._buckets[key] = (tokens - 1, now)


def _read_upstreams_yaml(path: str) -> dict | None:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


async def build_rate_limiter(path: str | None = None) -> RateLimiter:
    path = path or os.getenv("UPSTREAMS_PATH", "/app/src/upstreams.yaml")
    try:
        data = await asyncio.to_thread(_read_upstreams_yaml, path)
        config = RateLimitConfig.build((data or {}).get("rate_limits") or {})
    except Exception as exc:
        logger.error(
            "rate limit config load failed; limiter disabled: %s", type(exc).__name__
        )
        return RateLimiter(None, disabled=True)
    logger.info(
        "rate limits loaded: per_token=%d per_upstream=%d",
        len(config.per_token),
        len(config.per_upstream),
    )
    return RateLimiter(config)
