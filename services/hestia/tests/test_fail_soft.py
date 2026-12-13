import asyncio
import logging
from unittest.mock import AsyncMock, patch

import fail_soft as fail_soft_module
from fail_soft import fail_soft, fail_soft_call, fail_soft_ctx


def _run(coro):
    return asyncio.run(coro)


def test_fail_soft_async_happy_path_and_exception(caplog):
    @fail_soft(default="fallback")
    async def succeed():
        return "value"

    @fail_soft(default="fallback")
    async def fail():
        raise RuntimeError("boom")

    assert _run(succeed()) == "value"
    with caplog.at_level(logging.ERROR):
        assert _run(fail()) == "fallback"

    assert caplog.records[-1].levelno == logging.ERROR
    assert caplog.records[-1].exc_info


def test_fail_soft_sync_exception_returns_default():
    @fail_soft(default=42)
    def fail():
        raise RuntimeError("boom")

    assert fail() == 42


def test_fail_soft_callable_default_is_fresh():
    @fail_soft(default=list)
    def fail():
        raise RuntimeError("boom")

    first = fail()
    second = fail()

    assert first == []
    assert second == []
    assert first is not second


def test_fail_soft_call_supports_async_and_sync_functions():
    async_success = AsyncMock(return_value="async value")

    def sync_success():
        return "sync value"

    async def async_fail():
        raise RuntimeError("boom")

    assert _run(fail_soft_call(async_success, default="fallback")) == "async value"
    assert _run(fail_soft_call(async_fail, default="fallback")) == "fallback"
    assert _run(fail_soft_call(sync_success, default="fallback")) == "sync value"
    async_success.assert_awaited_once()


def test_fail_soft_ctx_happy_path():
    async def operation():
        async with fail_soft_ctx(default="fallback") as holder:
            holder.value = "value"
        return holder.value

    assert _run(operation()) == "value"


def test_fail_soft_ctx_exception_returns_default():
    async def operation():
        async with fail_soft_ctx(default="fallback") as holder:
            raise RuntimeError("boom")
        return holder.value

    assert _run(operation()) == "fallback"


def test_log_includes_correlation_id():
    logger = fail_soft_module.logging.getLogger("test")
    exc = RuntimeError("boom")

    with patch("fail_soft.get_correlation_id", return_value="abc-123"):
        with patch.object(logger, "log") as log:
            fail_soft_module._log(logger, "operation failed", exc, logging.ERROR)

    log.assert_called_once()
    args, kwargs = log.call_args
    assert "[correlation_id=abc-123]" in args[2]
    assert kwargs["exc_info"] is True
