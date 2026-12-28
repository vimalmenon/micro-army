"""Clio-backed storage for LLM provider configuration."""

import logging
from datetime import datetime, timezone
from uuid import uuid4

from clio_client import get_item_strict, put_item, query_items
from llm_config_models import (
    LLMConfig,
    LLMConfigCreate,
    LLMConfigUpdate,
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
