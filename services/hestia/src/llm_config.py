"""Clio-backed storage for LLM provider configuration."""

import logging
import os
import time
from datetime import datetime, timezone
from uuid import uuid4

import httpx

from clio_client import get_item_strict, put_item, query_items
from config import settings
from llm_config_models import (
    LLMConfig,
    LLMConfigCreate,
    LLMConfigTestRequest,
    LLMConfigTestResponse,
    LLMConfigUpdate,
    LLMProvider,
)

APP = "llm-configs"

logger = logging.getLogger(__name__)


def _now() -> str:
    """Return current UTC timestamp in ISO 8601 format."""
    return datetime.now(timezone.utc).isoformat()


async def create_llm_config(data: LLMConfigCreate) -> LLMConfig:
    """Create a new LLM config and store it in Clio.
    
    Args:
        data: LLM config creation data
        
    Returns:
        The created config with generated ID and timestamps
    """
    now = _now()
    config_id = str(uuid4())
    
    config = LLMConfig(
        id=config_id,
        provider=data.provider,
        model=data.model.strip(),
        api_key_ref=data.api_key_ref.strip(),
        agent_id=data.agent_id.strip() if data.agent_id else None,
        created_at=now,
        updated_at=now,
    )
    
    await put_item(
        APP,
        config_id,
        **config.model_dump(exclude={"id"}),
    )
    
    return config


async def get_llm_config(config_id: str) -> LLMConfig | None:
    """Retrieve an LLM config by ID.
    
    Args:
        config_id: The config ID
        
    Returns:
        The config if found, None otherwise
    """
    try:
        item = await get_item_strict(APP, config_id)
        if item is None:
            return None
        return LLMConfig.model_validate({"id": config_id, **item})
    except Exception as exc:
        logger.warning("Failed to get LLM config %s: %s", config_id, exc)
        return None


async def list_llm_configs(
    *,
    agent_id: str | None = None,
    provider: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[LLMConfig], int]:
    """List LLM configs with optional filters.
    
    Args:
        agent_id: Filter by agent ID (or None for global default)
        provider: Filter by provider
        limit: Maximum number of results
        offset: Pagination offset
        
    Returns:
        Tuple of (list of configs, total count)
    """
    try:
        items = await query_items(APP)
        
        # Apply filters
        filtered = []
        for item in items:
            config = LLMConfig.model_validate({"id": item["id"], **item})
            
            if agent_id is not None and config.agent_id != agent_id:
                continue
            if provider is not None and config.provider.value != provider:
                continue
            
            filtered.append(config)
        
        # Sort by created_at desc
        filtered.sort(key=lambda x: x.created_at, reverse=True)
        
        # Apply pagination
        total = len(filtered)
        paginated = filtered[offset : offset + limit]
        
        return paginated, total
    except Exception as exc:
        logger.error("Failed to list LLM configs: %s", exc)
        return [], 0


async def update_llm_config(
    config_id: str, data: LLMConfigUpdate
) -> LLMConfig | None:
    """Update an LLM config.
    
    Args:
        config_id: The config ID
        data: Update data
        
    Returns:
        The updated config, or None if not found
    """
    try:
        existing = await get_llm_config(config_id)
        if existing is None:
            return None
        
        # Update fields
        updates = data.model_dump(exclude_unset=True)
        updated_data = existing.model_dump()
        updated_data.update(updates)
        updated_data["updated_at"] = _now()
        
        updated = LLMConfig.model_validate(updated_data)
        
        await put_item(
            APP,
            config_id,
            **updated.model_dump(exclude={"id"}),
        )
        
        return updated
    except Exception as exc:
        logger.error("Failed to update LLM config %s: %s", config_id, exc)
        return None


async def delete_llm_config(config_id: str) -> bool:
    """Delete an LLM config.
    
    Args:
        config_id: The config ID
        
    Returns:
        True if deleted, False if not found
    """
    try:
        from clio_client import delete_item
        
        await delete_item(APP, config_id)
        return True
    except Exception as exc:
        logger.warning("Failed to delete LLM config %s: %s", config_id, exc)
        return False


async def get_global_default() -> LLMConfig | None:
    """Get the global default LLM config.
    
    Returns:
        The global default config, or None if not set
    """
    try:
        configs, _ = await list_llm_configs(agent_id=None, limit=1)
        return configs[0] if configs else None
    except Exception as exc:
        logger.error("Failed to get global default LLM config: %s", exc)
        return None


async def get_agent_config(agent_id: str) -> LLMConfig | None:
    """Get the LLM config for a specific agent.
    
    Args:
        agent_id: The agent ID
        
    Returns:
        The agent's config, or None if not set
    """
    try:
        configs, _ = await list_llm_configs(agent_id=agent_id, limit=1)
        return configs[0] if configs else None
    except Exception as exc:
        logger.error("Failed to get LLM config for agent %s: %s", agent_id, exc)
        return None


async def get_effective_config(agent_id: str) -> LLMConfig | None:
    """Get the effective LLM config for an agent.
    
    Returns agent-specific config if set, otherwise global default.
    
    Args:
        agent_id: The agent ID
        
    Returns:
        The effective config, or None if not configured
    """
    agent_config = await get_agent_config(agent_id)
    if agent_config:
        return agent_config
    
    return await get_global_default()


DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_ALIBABA_BASE_URL = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
DEFAULT_LLM_TEST_TIMEOUT_SECONDS = 15.0
_PROVIDER_KEY_ENV = {
    LLMProvider.DEEPSEEK: "DEEPSEEK_API_KEY",
    LLMProvider.ALIBABA: "DASHSCOPE_API_KEY",
}


def _redact(text: str, key: str | None) -> str:
    """Remove a secret key from an error message."""
    if key and text:
        return text.replace(key, "[redacted]")
    return text


def _llm_test_timeout() -> float:
    configured = os.getenv("LLM_TEST_TIMEOUT_SECONDS", "").strip()
    if configured:
        try:
            value = float(configured)
            if value > 0:
                return value
        except ValueError:
            logger.warning("Invalid LLM_TEST_TIMEOUT_SECONDS=%r; using default", configured)
    return DEFAULT_LLM_TEST_TIMEOUT_SECONDS


def _provider_chat_url(provider: LLMProvider) -> str:
    if provider == LLMProvider.DEEPSEEK:
        explicit = os.getenv("DEEPSEEK_CHAT_URL", "").strip()
        if explicit:
            return explicit
        base = os.getenv("DEEPSEEK_BASE_URL", DEFAULT_DEEPSEEK_BASE_URL).strip()
    else:
        explicit = os.getenv("DASHSCOPE_CHAT_URL", "").strip()
        if explicit:
            return explicit
        base = (os.getenv("DASHSCOPE_BASE_URL") or settings.dashscope_base_url).strip()
        base = base or DEFAULT_ALIBABA_BASE_URL
    base = base.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def _resolve_api_key(request: LLMConfigTestRequest) -> str | None:
    raw_key = (request.api_key or "").strip()
    if raw_key:
        return raw_key

    ref = (request.api_key_ref or "").strip()
    if ref:
        env_value = os.getenv(ref, "").strip()
        if env_value:
            return env_value
        # Allow references written as settings names (e.g. deepseek_api_key).
        setting_name = ref.lower()
        if setting_name in {"deepseek_api_key", "dashscope_api_key"}:
            configured = getattr(settings, setting_name, "")
            if configured and configured.strip():
                return configured.strip()
        # A direct key-like reference is also usable (caller may have passed a key).
        if ref.startswith(("sk-", "sk_", "test-")):
            return ref

    provider_env = _PROVIDER_KEY_ENV.get(request.provider)
    if provider_env:
        provider_value = os.getenv(provider_env, "").strip()
        if provider_value:
            return provider_value
        setting_name = provider_env.lower()
        configured = getattr(settings, setting_name, "")
        if isinstance(configured, str) and configured.strip():
            return configured.strip()
    return None


async def _send_chat_completion(
    url: str,
    headers: dict[str, str],
    payload: dict,
    timeout: float,
) -> httpx.Response:
    """Send a minimal chat completion request to test connectivity."""
    async with httpx.AsyncClient(timeout=timeout) as client:
        return await client.post(url, json=payload, headers=headers)


async def test_llm_connection(request: LLMConfigTestRequest) -> LLMConfigTestResponse:
    """Test an LLM provider/model/API-key connection and report latency.

    Returns success=false with an explanatory error instead of raising, so the
    UI can display connection failures inline. latency_ms is always populated
    (rounded to 0.01 ms) for completed and failed attempts.
    """
    started = time.perf_counter()
    api_key = _resolve_api_key(request)
    if not api_key:
        return LLMConfigTestResponse(
            success=False,
            latency_ms=0.0,
            error="API key is required",
        )

    provider = request.provider
    url = _provider_chat_url(provider)
    timeout = _llm_test_timeout()
    payload = {
        "model": request.model.strip(),
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 1,
        "stream": False,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    try:
        response = await _send_chat_completion(url, headers, payload, timeout)
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        if 200 <= response.status_code < 300:
            return LLMConfigTestResponse(
                success=True,
                latency_ms=latency_ms,
                error=None,
            )
        detail = _redact((response.text or "").strip(), api_key)[:300]
        message = f"{provider.value} returned HTTP {response.status_code}"
        if detail:
            message = f"{message}: {detail}"
        return LLMConfigTestResponse(
            success=False,
            latency_ms=latency_ms,
            error=message,
        )
    except httpx.TimeoutException:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        logger.warning("LLM connection test timed out for provider %s", provider.value)
        return LLMConfigTestResponse(
            success=False,
            latency_ms=latency_ms,
            error=f"{provider.value} connection timed out",
        )
    except httpx.HTTPError as exc:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        message = _redact(str(exc), api_key)
        logger.warning("LLM connection test failed for provider %s: %s", provider.value, message)
        return LLMConfigTestResponse(
            success=False,
            latency_ms=latency_ms,
            error=f"{provider.value} connection failed: {message}",
        )
    except Exception as exc:
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        message = _redact(str(exc), api_key)
        logger.warning(
            "Unexpected LLM connection test error for provider %s: %s",
            provider.value,
            message,
        )
        return LLMConfigTestResponse(
            success=False,
            latency_ms=latency_ms,
            error=f"{provider.value} connection failed: {message}",
        )


# Convenience alias for callers/tests that refer to test_connection directly.
test_connection = test_llm_connection
