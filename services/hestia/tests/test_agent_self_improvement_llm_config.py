"""Tests for wiring LLM config into the daily self-improvement digest (COM-25)."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import agent_self_improvement_daily as daily
from llm_config_models import LLMConfig


def _config(agent_id="oracle", provider="deepseek", model="deepseek-chat"):
    return LLMConfig(
        id="cfg-1",
        provider=provider,
        model=model,
        api_key_ref="DEEPSEEK_API_KEY",
        agent_id=agent_id,
        created_at="2026-12-28T00:00:00+00:00",
        updated_at="2026-12-28T00:00:00+00:00",
    )


def _response(content: str, status_code: int = 200):
    return SimpleNamespace(
        status_code=status_code,
        json=lambda: {"choices": [{"message": {"content": content}}]},
    )


def test_resolve_agent_llm_config_uses_agent_override(monkeypatch):
    monkeypatch.setattr(
        daily, "get_effective_config", AsyncMock(return_value=_config(agent_id="oracle"))
    )
    resolved = asyncio.run(daily.resolve_agent_llm_config("oracle"))

    assert resolved["provider"] == "deepseek"
    assert resolved["model"] == "deepseek-chat"
    assert resolved["api_key_ref"] == "DEEPSEEK_API_KEY"
    assert resolved["source"] == "agent"
    assert resolved["inherited"] is False


def test_resolve_agent_llm_config_falls_back_to_global_default(monkeypatch):
    monkeypatch.setattr(daily, "get_effective_config", AsyncMock(return_value=None))
    monkeypatch.setattr(daily, "get_agent_config", AsyncMock(return_value=None))
    monkeypatch.setattr(
        daily, "get_global_default", AsyncMock(return_value=_config(agent_id=None))
    )
    resolved = asyncio.run(daily.resolve_agent_llm_config("seo"))

    assert resolved["provider"] == "deepseek"
    assert resolved["source"] == "global"
    assert resolved["inherited"] is True
    assert resolved["agent_id"] is None


def test_resolve_agent_llm_config_handles_dict_configs_and_errors(monkeypatch):
    monkeypatch.setattr(
        daily,
        "get_effective_config",
        AsyncMock(
            return_value={
                "id": "cfg-2",
                "provider": "alibaba",
                "model": "qwen-plus",
                "api_key_ref": "DASHSCOPE_API_KEY",
                "agent_id": "oracle",
            }
        ),
    )
    resolved = asyncio.run(daily.resolve_agent_llm_config("oracle"))
    assert resolved["provider"] == "alibaba"
    assert resolved["model"] == "qwen-plus"

    monkeypatch.setattr(
        daily, "get_effective_config", AsyncMock(side_effect=RuntimeError("clio down"))
    )
    monkeypatch.setattr(daily, "get_agent_config", AsyncMock(side_effect=RuntimeError("down")))
    monkeypatch.setattr(daily, "get_global_default", AsyncMock(side_effect=RuntimeError("down")))
    assert asyncio.run(daily.resolve_agent_llm_config("oracle")) is None


def test_generate_llm_suggestions_uses_configured_provider_model_key(monkeypatch):
    captured = {}

    async def fake_send(url, headers, payload, timeout):
        captured.update(url=url, headers=headers, payload=payload, timeout=timeout)
        return _response(
            json.dumps(
                [
                    {"area": "prompt", "suggestion": "Add guardrails"},
                    {"area": "unknown", "suggestion": "Verify evidence"},
                    {"area": "skills", "suggestion": ""},
                ]
            )
        )

    monkeypatch.setattr(daily, "_resolve_api_key", lambda request: "sk-test")
    monkeypatch.setattr(
        daily,
        "_provider_chat_url",
        lambda provider: f"https://{getattr(provider, 'value', provider)}/v1/chat/completions",
    )
    monkeypatch.setattr(daily, "_send_chat_completion", fake_send)

    suggestions = asyncio.run(
        daily.generate_llm_suggestions(
            "oracle",
            {"total_outcomes": 2, "success_rate": 0.5},
            {"status": "ok", "count": 1},
            {"changed": False},
            {"provider": "deepseek", "model": "deepseek-chat", "api_key_ref": "DEEPSEEK_API_KEY"},
        )
    )

    assert suggestions == [
        {"area": "prompt", "suggestion": "Add guardrails"},
        {"area": "prompt", "suggestion": "Verify evidence"},
    ]
    assert captured["url"] == "https://deepseek/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer sk-test"
    assert captured["payload"]["model"] == "deepseek-chat"
    assert captured["payload"]["messages"][0]["role"] == "system"
    assert "oracle" in captured["payload"]["messages"][1]["content"]


def test_generate_llm_suggestions_fail_soft(monkeypatch):
    monkeypatch.setattr(daily, "_resolve_api_key", lambda request: "sk-test")
    monkeypatch.setattr(daily, "_provider_chat_url", lambda provider: "https://example/chat")
    monkeypatch.setattr(
        daily,
        "_send_chat_completion",
        AsyncMock(return_value=_response("not json")),
    )
    assert (
        asyncio.run(
            daily.generate_llm_suggestions(
                "oracle", {}, {}, {}, {"provider": "deepseek", "model": "deepseek-chat"}
            )
        )
        is None
    )

    monkeypatch.setattr(
        daily,
        "_send_chat_completion",
        AsyncMock(side_effect=RuntimeError("network down")),
    )
    assert (
        asyncio.run(
            daily.generate_llm_suggestions(
                "oracle", {}, {}, {}, {"provider": "deepseek", "model": "deepseek-chat"}
            )
        )
        is None
    )

    monkeypatch.setattr(daily, "_resolve_api_key", lambda request: None)
    assert (
        asyncio.run(
            daily.generate_llm_suggestions(
                "oracle", {}, {}, {}, {"provider": "deepseek", "model": "deepseek-chat"}
            )
        )
        is None
    )
    assert (
        asyncio.run(daily.generate_llm_suggestions("oracle", {}, {}, {}, None)) is None
    )


def _patch_run(monkeypatch, configs, llm_return):
    monkeypatch.setattr(
        daily,
        "run_lessons_digests",
        AsyncMock(
            return_value={
                "processed": 2,
                "changed": 0,
                "dry_run": False,
                "error": None,
                "agents": [
                    {"agent_id": "oracle", "changed": False, "error": None},
                    {"agent_id": "seo", "changed": False, "error": None},
                ],
            }
        ),
    )
    monkeypatch.setattr(daily, "list_outcomes", AsyncMock(return_value=[]))

    async def reviews_objectives(agent_id):
        return {
            "status": "ok",
            "count": 1,
            "objectives": ["Goal"],
            "source": "role_default",
            "stored": False,
            "derived": True,
            "error": None,
        }

    monkeypatch.setattr(daily, "review_objectives", reviews_objectives)
    monkeypatch.setattr(daily, "resolve_agent_llm_config", AsyncMock(side_effect=lambda a: configs.get(a)))
    monkeypatch.setattr(daily, "generate_llm_suggestions", AsyncMock(side_effect=llm_return))
    put_item = AsyncMock()
    monkeypatch.setattr(daily, "put_item", put_item)
    return put_item


def test_run_daily_uses_per_agent_llm_config_and_llm_suggestions(monkeypatch):
    oracle_cfg = {
        "provider": "deepseek",
        "model": "deepseek-chat",
        "api_key_ref": "DEEPSEEK_API_KEY",
        "source": "agent",
        "inherited": False,
    }
    global_cfg = {
        "provider": "alibaba",
        "model": "qwen-plus",
        "api_key_ref": "DASHSCOPE_API_KEY",
        "source": "global",
        "inherited": True,
    }
    calls = []

    async def llm_suggestions(agent_id, *args):
        calls.append(agent_id)
        return [{"area": "prompt", "suggestion": f"{agent_id} llm suggestion"}]

    put_item = _patch_run(
        monkeypatch,
        {"oracle": oracle_cfg, "seo": global_cfg},
        llm_suggestions,
    )

    result = asyncio.run(daily.run_daily_self_improvement(["oracle", "seo"]))

    assert calls == ["oracle", "seo"]
    oracle_review, seo_review = result["agents"]
    assert oracle_review["llm_config"] == oracle_cfg
    assert oracle_review["suggestions"] == [
        {"area": "prompt", "suggestion": "oracle llm suggestion"}
    ]
    assert seo_review["llm_config"] == global_cfg
    assert seo_review["suggestions"] == [
        {"area": "prompt", "suggestion": "seo llm suggestion"}
    ]
    assert put_item.await_args_list[0].kwargs["llm_config"] == oracle_cfg


def test_run_daily_falls_back_to_rules_when_llm_suggestions_fail(monkeypatch):
    cfg = {
        "provider": "deepseek",
        "model": "deepseek-chat",
        "api_key_ref": "DEEPSEEK_API_KEY",
        "source": "global",
        "inherited": True,
    }
    _patch_run(monkeypatch, {"oracle": cfg}, AsyncMock(return_value=None))

    result = asyncio.run(daily.run_daily_self_improvement(["oracle"]))

    review = result["agents"][0]
    assert review["llm_config"] == cfg
    # deterministic fallback (no outcomes, objectives present -> data suggestion)
    assert [item["area"] for item in review["suggestions"]] == ["data"]


def test_run_daily_works_without_llm_config(monkeypatch):
    _patch_run(monkeypatch, {"oracle": None}, AsyncMock(return_value=None))

    result = asyncio.run(daily.run_daily_self_improvement(["oracle"]))

    review = result["agents"][0]
    assert review["llm_config"] is None
    assert review["suggestions"]
