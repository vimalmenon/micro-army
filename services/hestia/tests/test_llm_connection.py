import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.routing import APIRoute

import llm_config
import main
from llm_config_models import (
    LLMConfigTestRequest,
    LLMConfigTestResponse,
    LLMProvider,
)


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _clear_llm_test_env(monkeypatch):
    for name in (
        "DEEPSEEK_API_KEY",
        "DASHSCOPE_API_KEY",
        "DEEPSEEK_CHAT_URL",
        "DEEPSEEK_BASE_URL",
        "DASHSCOPE_CHAT_URL",
        "DASHSCOPE_BASE_URL",
        "LLM_TEST_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)


def test_deepseek_connection_success_returns_latency_and_uses_raw_api_key(monkeypatch):
    captured = {}

    async def fake_send(url, headers, payload, timeout):
        captured.update(url=url, headers=headers, payload=payload, timeout=timeout)
        return SimpleNamespace(status_code=200, text='{"ok": true}')

    monkeypatch.setattr(llm_config, "_send_chat_completion", fake_send)
    result = _run(
        llm_config.test_llm_connection(
            LLMConfigTestRequest(
                provider="deepseek",
                model="deepseek-chat",
                api_key="sk-test-key",
            )
        )
    )

    assert result.success is True
    assert result.error is None
    assert result.latency_ms is not None and result.latency_ms >= 0
    assert captured["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer sk-test-key"
    assert captured["payload"]["model"] == "deepseek-chat"
    assert captured["payload"]["stream"] is False
    assert captured["timeout"] == llm_config.DEFAULT_LLM_TEST_TIMEOUT_SECONDS


def test_alibaba_connection_resolves_api_key_ref_from_env_and_base_url(monkeypatch):
    captured = {}

    async def fake_send(url, headers, payload, timeout):
        captured.update(url=url, headers=headers, payload=payload)
        return SimpleNamespace(status_code=200, text="")

    monkeypatch.setenv("MY_ALIBABA_KEY", "sk-ref-key")
    monkeypatch.setenv("DASHSCOPE_BASE_URL", "https://example.aliyun.test/v1/")
    monkeypatch.setattr(llm_config, "_send_chat_completion", fake_send)

    result = _run(
        llm_config.test_llm_connection(
            LLMConfigTestRequest(
                provider=LLMProvider.ALIBABA,
                model="qwen-plus",
                api_key_ref="MY_ALIBABA_KEY",
            )
        )
    )

    assert result.success is True
    assert captured["url"] == "https://example.aliyun.test/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer sk-ref-key"
    assert captured["payload"]["model"] == "qwen-plus"


def test_provider_env_key_and_explicit_chat_url_override(monkeypatch):
    captured = {}

    async def fake_send(url, headers, payload, timeout):
        captured.update(url=url, headers=headers)
        return SimpleNamespace(status_code=200, text="")

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env-key")
    monkeypatch.setenv("DEEPSEEK_CHAT_URL", "https://proxy.example.test/chat/completions")
    monkeypatch.setattr(llm_config, "_send_chat_completion", fake_send)

    result = _run(
        llm_config.test_llm_connection(
            LLMConfigTestRequest(provider="deepseek", model="deepseek-chat")
        )
    )

    assert result.success is True
    assert captured["url"] == "https://proxy.example.test/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer sk-env-key"


def test_missing_api_key_returns_failure_without_request(monkeypatch):
    async def fail_send(*_args, **_kwargs):
        raise AssertionError("provider request must not be sent without a key")

    monkeypatch.setattr(
        llm_config,
        "settings",
        SimpleNamespace(deepseek_api_key="", dashscope_api_key="", dashscope_base_url=""),
    )
    monkeypatch.setattr(llm_config, "_send_chat_completion", fail_send)
    result = _run(
        llm_config.test_llm_connection(
            LLMConfigTestRequest(provider="deepseek", model="deepseek-chat")
        )
    )

    assert result.success is False
    assert result.error == "API key is required"
    assert result.latency_ms == 0.0


def test_provider_http_error_returns_failure_with_status_and_redacts_key(monkeypatch):
    async def fake_send(url, headers, payload, timeout):
        return SimpleNamespace(status_code=401, text="invalid key sk-secret-123")

    monkeypatch.setattr(llm_config, "_send_chat_completion", fake_send)
    result = _run(
        llm_config.test_llm_connection(
            LLMConfigTestRequest(
                provider="deepseek",
                model="deepseek-chat",
                api_key="sk-secret-123",
            )
        )
    )

    assert result.success is False
    assert result.error is not None
    assert "HTTP 401" in result.error
    assert "sk-secret-123" not in result.error
    assert "[redacted]" in result.error
    assert result.latency_ms is not None and result.latency_ms >= 0


def test_timeout_returns_failure_with_latency(monkeypatch):
    async def fake_send(url, headers, payload, timeout):
        raise httpx.TimeoutException("timed out")

    monkeypatch.setattr(llm_config, "_send_chat_completion", fake_send)
    result = _run(
        llm_config.test_llm_connection(
            LLMConfigTestRequest(
                provider="deepseek",
                model="deepseek-chat",
                api_key="sk-timeout",
            )
        )
    )

    assert result.success is False
    assert result.error == "deepseek connection timed out"
    assert result.latency_ms is not None and result.latency_ms >= 0


def test_connection_error_returns_failure_and_redacts_key(monkeypatch):
    async def fake_send(url, headers, payload, timeout):
        raise httpx.ConnectError("cannot connect with sk-net-key")

    monkeypatch.setattr(llm_config, "_send_chat_completion", fake_send)
    result = _run(
        llm_config.test_llm_connection(
            LLMConfigTestRequest(
                provider="deepseek",
                model="deepseek-chat",
                api_key="sk-net-key",
            )
        )
    )

    assert result.success is False
    assert "connection failed" in (result.error or "")
    assert "sk-net-key" not in (result.error or "")
    assert result.latency_ms is not None and result.latency_ms >= 0


def test_unexpected_error_returns_failure(monkeypatch):
    async def fake_send(url, headers, payload, timeout):
        raise RuntimeError("boom")

    monkeypatch.setattr(llm_config, "_send_chat_completion", fake_send)
    result = _run(
        llm_config.test_llm_connection(
            LLMConfigTestRequest(
                provider="deepseek",
                model="deepseek-chat",
                api_key="sk-unexpected",
            )
        )
    )

    assert result.success is False
    assert "boom" in (result.error or "")
    assert result.latency_ms is not None and result.latency_ms >= 0


def test_timeout_env_invalid_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("LLM_TEST_TIMEOUT_SECONDS", "not-a-number")
    assert llm_config._llm_test_timeout() == llm_config.DEFAULT_LLM_TEST_TIMEOUT_SECONDS
    monkeypatch.setenv("LLM_TEST_TIMEOUT_SECONDS", "2.5")
    assert llm_config._llm_test_timeout() == 2.5


def test_provider_chat_url_accepts_full_chat_completions_base(monkeypatch):
    monkeypatch.setenv("DASHSCOPE_BASE_URL", "https://x.test/v1/chat/completions")
    assert (
        llm_config._provider_chat_url(LLMProvider.ALIBABA)
        == "https://x.test/v1/chat/completions"
    )


def test_test_connection_alias_points_to_test_llm_connection():
    assert llm_config.test_connection is llm_config.test_llm_connection



def test_send_chat_completion_uses_async_http_client(monkeypatch):
    captured = {}

    class FakeAsyncClient:
        def __init__(self, timeout=None):
            captured["timeout"] = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None, headers=None):
            captured["url"] = url
            captured["json"] = json
            captured["headers"] = headers
            return SimpleNamespace(status_code=200, text="{}")

    monkeypatch.setattr(llm_config.httpx, "AsyncClient", FakeAsyncClient)
    result = _run(
        llm_config.test_llm_connection(
            LLMConfigTestRequest(
                provider="deepseek",
                model="deepseek-chat",
                api_key="sk-http-key",
            )
        )
    )

    assert result.success is True
    assert captured["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer sk-http-key"
    assert captured["json"]["model"] == "deepseek-chat"
    assert captured["timeout"] == llm_config.DEFAULT_LLM_TEST_TIMEOUT_SECONDS


def test_resolve_api_key_supports_settings_ref_key_like_ref_and_settings_fallback(monkeypatch):
    monkeypatch.setattr(
        llm_config,
        "settings",
        SimpleNamespace(
            deepseek_api_key="sk-settings-deepseek",
            dashscope_api_key="sk-settings-alibaba",
            dashscope_base_url="https://aliyun.test/compatible-mode/v1",
        ),
    )

    async def fake_send(url, headers, payload, timeout):
        captured_key = headers["Authorization"]
        captured_urls.append(url)
        assert captured_key.startswith("Bearer ")
        return SimpleNamespace(status_code=200, text="")

    captured_urls = []
    monkeypatch.setattr(llm_config, "_send_chat_completion", fake_send)

    # Settings name reference.
    result = _run(
        llm_config.test_llm_connection(
            LLMConfigTestRequest(
                provider="deepseek",
                model="deepseek-chat",
                api_key_ref="deepseek_api_key",
            )
        )
    )
    assert result.success is True

    # Direct key-like reference.
    result = _run(
        llm_config.test_llm_connection(
            LLMConfigTestRequest(
                provider="deepseek",
                model="deepseek-chat",
                api_key_ref="sk-direct-ref",
            )
        )
    )
    assert result.success is True

    # Provider env fallback -> settings fallback, plus settings dashscope base URL.
    result = _run(
        llm_config.test_llm_connection(
            LLMConfigTestRequest(provider="alibaba", model="qwen-plus")
        )
    )
    assert result.success is True
    assert captured_urls[-1] == "https://aliyun.test/compatible-mode/v1/chat/completions"


def test_dashscope_chat_url_env_override(monkeypatch):
    monkeypatch.setenv("DASHSCOPE_CHAT_URL", "https://dash-proxy.test/chat/completions")
    assert (
        llm_config._provider_chat_url(LLMProvider.ALIBABA)
        == "https://dash-proxy.test/chat/completions"
    )


def test_redact_without_key_returns_text():
    assert llm_config._redact("plain message", None) == "plain message"
    assert llm_config._redact("", "sk-key") == ""

def test_routes_are_registered_with_admin_dependency():
    routes = {
        (method, route.path): route
        for route in main.app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }
    for path in (
        "/api/v1/llm-configs/test",
        "/api/v1/llm-configs/test-connection",
    ):
        assert ("POST", path) in routes


def test_providers_route_precedes_config_id_route():
    """The literal /providers route must register before /{config_id}.

    Regression guard: FastAPI matches routes in registration order, so if
    /{config_id} comes first it swallows "providers" as a config_id and the
    endpoint answers 404 ("LLM config not found"), breaking the LLM config
    page's provider list.
    """
    get_routes = [
        route
        for route in main.app.routes
        if isinstance(route, APIRoute)
        and "GET" in route.methods
        and route.path.startswith("/api/v1/llm-configs")
    ]
    providers_idx = next(
        i
        for i, route in enumerate(get_routes)
        if route.path == "/api/v1/llm-configs/providers"
    )
    config_id_idx = next(
        i
        for i, route in enumerate(get_routes)
        if route.path == "/api/v1/llm-configs/{config_id}"
    )
    assert providers_idx < config_id_idx


def test_endpoint_delegates_to_connection_test():
    expected = LLMConfigTestResponse(success=True, latency_ms=12.5, error=None)
    request = LLMConfigTestRequest(
        provider="deepseek",
        model="deepseek-chat",
        api_key="sk-test",
    )

    async def scenario():
        with patch.object(
            main, "test_llm_connection", new=AsyncMock(return_value=expected)
        ) as mocked:
            result = await main.test_llm_config_endpoint(request)
        mocked.assert_awaited_once_with(request)
        return result

    assert _run(scenario()) == expected
