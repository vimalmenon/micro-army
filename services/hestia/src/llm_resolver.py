"""Resolve the effective LLM configuration for an agent.

Resolves the LLM provider/model/API key to use for a given agent, following the
hierarchy: agent-specific config → global default → system settings fallback.

This centralizes the "which LLM should this agent use" decision so that the
daily digest and other agent-facing features respect the per-agent overrides
configured in the admin UI.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from config import settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResolvedLLMConfig:
    """A fully resolved LLM configuration ready to use."""

    provider: str
    model: str
    base_url: str
    api_key: str
    source: str  # "agent", "global", or "system"


# Provider → base URL mapping
PROVIDER_BASE_URLS = {
    "deepseek": "https://api.deepseek.com/v1",
    "alibaba": settings.dashscope_base_url,
}


def _system_fallback() -> ResolvedLLMConfig:
    """Build a resolved config from system settings (DeepSeek defaults)."""
    return ResolvedLLMConfig(
        provider="deepseek",
        model="deepseek-chat",
        base_url="https://api.deepseek.com/v1",
        api_key=settings.deepseek_api_key,
        source="system",
    )


async def resolve_llm_config(agent_id: str | None = None) -> ResolvedLLMConfig:
    """Resolve the LLM config for an agent.

    Order of precedence:
    1. Agent-specific override (from Clio llm-configs)
    2. Global default (from Clio llm-configs)
    3. System settings (DeepSeek defaults)

    Args:
        agent_id: The agent ID (or None for global/system resolution)

    Returns:
        A fully resolved LLM config.
    """
    # Try to load from Clio configs (agent-specific then global default)
    try:
        from llm_config import get_effective_config
        from infisical_client import get_secret_value

        effective = await get_effective_config(agent_id) if agent_id else None
        if effective:
            api_key = get_secret_value(effective.api_key_ref)
            if not api_key:
                # Fall back to env-based key for the provider
                api_key = _env_key_for_provider(effective.provider.value)

            provider = effective.provider.value
            base_url = PROVIDER_BASE_URLS.get(provider, "https://api.deepseek.com/v1")

            source = "agent" if effective.agent_id else "global"
            return ResolvedLLMConfig(
                provider=provider,
                model=effective.model,
                base_url=base_url,
                api_key=api_key,
                source=source,
            )
    except Exception as exc:
        logger.warning("Failed to resolve LLM config from Clio: %s", exc)

    # Fall back to system settings
    return _system_fallback()


def _env_key_for_provider(provider: str) -> str:
    """Get the API key for a provider from environment settings."""
    if provider == "deepseek":
        return settings.deepseek_api_key
    if provider == "alibaba":
        return settings.dashscope_api_key
    return ""
