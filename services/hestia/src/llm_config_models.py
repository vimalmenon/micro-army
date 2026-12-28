"""Pydantic models for LLM provider configuration."""

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class LLMProvider(str, Enum):
    """Supported LLM providers."""

    DEEPSEEK = "deepseek"
    ALIBABA = "alibaba"


# Available models per provider
PROVIDER_MODELS = {
    LLMProvider.DEEPSEEK: [
        "deepseek-chat",
        "deepseek-coder",
        "deepseek-reasoner",
    ],
    LLMProvider.ALIBABA: [
        "qwen-plus",
        "qwen-max",
        "qwen-turbo",
        "qwen-long",
    ],
}


class LLMConfig(BaseModel):
    """LLM provider configuration."""

    id: str = Field(..., description="Unique identifier (UUID)")
    provider: LLMProvider = Field(..., description="LLM provider")
    model: str = Field(..., min_length=1, description="Model name")
    api_key_ref: str = Field(
        ..., min_length=1, description="Reference to API key in Infisical"
    )
    agent_id: Optional[str] = Field(
        None, description="Agent ID (null for global default)"
    )
    created_at: str = Field(..., description="ISO 8601 timestamp of creation")
    updated_at: str = Field(..., description="ISO 8601 timestamp of last update")

    @field_validator("model")
    @classmethod
    def validate_model(cls, v: str, info) -> str:
        """Validate that model is valid for the provider."""
        # This will be validated after provider is set
        return v


class LLMConfigCreate(BaseModel):
    """Request model for creating LLM config."""

    provider: LLMProvider = Field(..., description="LLM provider")
    model: str = Field(..., min_length=1, description="Model name")
    api_key_ref: str = Field(
        ..., min_length=1, description="Reference to API key in Infisical"
    )
    agent_id: Optional[str] = Field(
        None, description="Agent ID (null for global default)"
    )

    @field_validator("model")
    @classmethod
    def validate_model(cls, v: str, info) -> str:
        """Validate that model is valid for the provider."""
        provider = info.data.get("provider")
        if provider and v not in PROVIDER_MODELS.get(provider, []):
            raise ValueError(
                f"Model '{v}' not available for provider '{provider}'. "
                f"Available: {PROVIDER_MODELS.get(provider, [])}"
            )
        return v


class LLMConfigUpdate(BaseModel):
    """Request model for updating LLM config."""

    provider: Optional[LLMProvider] = Field(None, description="LLM provider")
    model: Optional[str] = Field(None, min_length=1, description="Model name")
    api_key_ref: Optional[str] = Field(
        None, min_length=1, description="Reference to API key in Infisical"
    )


class LLMConfigListResponse(BaseModel):
    """Response model for listing LLM configs."""

    items: list[LLMConfig] = Field(default_factory=list)
    total: int = Field(..., description="Total number of configs")


class LLMConfigTestRequest(BaseModel):
    """Request model for testing LLM connection."""

    provider: LLMProvider = Field(..., description="LLM provider")
    model: str = Field(..., min_length=1, description="Model name")
    api_key: Optional[str] = Field(
        None, description="API key value to test (preferred for connection tests)"
    )
    api_key_ref: Optional[str] = Field(
        None, description="Reference to API key in Infisical or environment variable name"
    )


class LLMConfigTestResponse(BaseModel):
    """Response model for LLM connection test."""

    success: bool = Field(..., description="Whether the test succeeded")
    latency_ms: Optional[float] = Field(None, description="Response latency in ms")
    error: Optional[str] = Field(None, description="Error message if failed")
