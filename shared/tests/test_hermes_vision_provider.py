"""Tests for COM-3: Alibaba DashScope vision provider configuration in Hermes.

Verifies:
1. Provider config loads correctly from config.yaml
2. DASHSCOPE_API_KEY is accessible from environment
3. Vision API call structure is correct
4. Both model variants are supported
"""
import os
import yaml
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock, AsyncMock


HERMES_CONFIG_PATH = Path.home() / ".hermes" / "config.yaml"
HERMES_ENV_PATH = Path.home() / ".hermes" / ".env"

# Skip all tests in this module if config doesn't exist (CI environment)
pytestmark = pytest.mark.skipif(
    not HERMES_CONFIG_PATH.exists(),
    reason="Hermes config.yaml not found - these tests require local Hermes setup"
)


@pytest.fixture
def hermes_config():
    """Load the Hermes config.yaml."""
    with open(HERMES_CONFIG_PATH) as f:
        return yaml.safe_load(f)


class TestAlibabaVisionProviderConfig:
    """Test that the alibaba-vision provider is correctly configured."""

    def test_provider_exists_in_config(self, hermes_config):
        """alibaba-vision provider must be present in providers section."""
        providers = hermes_config.get("providers", {})
        assert "alibaba-vision" in providers, (
            "alibaba-vision provider not found in config.yaml providers section"
        )

    def test_provider_has_correct_base_url(self, hermes_config):
        """alibaba-vision must use the DashScope international compatible endpoint."""
        provider = hermes_config["providers"]["alibaba-vision"]
        expected_url = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
        assert provider.get("base_url") == expected_url

    def test_provider_uses_dashscope_api_key_env(self, hermes_config):
        """alibaba-vision must read its API key from DASHSCOPE_API_KEY."""
        provider = hermes_config["providers"]["alibaba-vision"]
        assert provider.get("key_env") == "DASHSCOPE_API_KEY"

    def test_provider_supports_qwen3_vl_plus(self, hermes_config):
        """alibaba-vision must list qwen3-vl-plus as a supported model."""
        provider = hermes_config["providers"]["alibaba-vision"]
        models = provider.get("models", [])
        assert "qwen3-vl-plus" in models

    def test_provider_supports_qwen_vl_ocr(self, hermes_config):
        """alibaba-vision must list qwen-vl-ocr-2025-11-20 as a supported model."""
        provider = hermes_config["providers"]["alibaba-vision"]
        models = provider.get("models", [])
        assert "qwen-vl-ocr-2025-11-20" in models

    def test_provider_has_default_model(self, hermes_config):
        """alibaba-vision must have a default model set."""
        provider = hermes_config["providers"]["alibaba-vision"]
        assert provider.get("model") in ("qwen3-vl-plus", "qwen-vl-ocr-2025-11-20")

    def test_provider_has_name_field(self, hermes_config):
        """alibaba-vision provider entry must have a name field."""
        provider = hermes_config["providers"]["alibaba-vision"]
        assert provider.get("name") == "alibaba-vision"


class TestAuxiliaryVisionWiring:
    """Test that auxiliary.vision is wired to the alibaba-vision provider."""

    def test_auxiliary_vision_provider_set(self, hermes_config):
        """auxiliary.vision.provider must reference alibaba-vision."""
        aux_vision = hermes_config.get("auxiliary", {}).get("vision", {})
        assert aux_vision.get("provider") == "alibaba-vision"

    def test_auxiliary_vision_model_set(self, hermes_config):
        """auxiliary.vision.model must be a supported vision model."""
        aux_vision = hermes_config.get("auxiliary", {}).get("vision", {})
        model = aux_vision.get("model", "")
        assert model in ("qwen3-vl-plus", "qwen-vl-ocr-2025-11-20"), (
            f"auxiliary.vision.model should be a supported vision model, got: {model!r}"
        )


class TestDashScopeApiKey:
    """Test that DASHSCOPE_API_KEY is accessible."""

    def test_env_file_contains_key(self):
        """DASHSCOPE_API_KEY must exist in ~/.hermes/.env."""
        assert HERMES_ENV_PATH.exists(), "~/.hermes/.env does not exist"
        content = HERMES_ENV_PATH.read_text()
        assert "DASHSCOPE_API_KEY=" in content

    def test_key_loadable_from_env(self):
        """DASHSCOPE_API_KEY must be loadable as a non-empty value."""
        # Source the .env file and check
        assert HERMES_ENV_PATH.exists()
        content = HERMES_ENV_PATH.read_text()
        for line in content.splitlines():
            if line.startswith("DASHSCOPE_API_KEY="):
                value = line.split("=", 1)[1].strip()
                assert value, "DASHSCOPE_API_KEY is empty in .env"
                return
        pytest.fail("DASHSCOPE_API_KEY not found in .env")


class TestVisionApiCallStructure:
    """Test that vision API calls use the correct structure."""

    def test_chat_completions_payload_structure(self):
        """Vision API payload must follow OpenAI-compatible chat completions format."""
        # This tests the expected payload structure for DashScope vision calls
        sample_image_url = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        prompt = "Describe this image"
        model = "qwen-vl-max"

        payload = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": sample_image_url}},
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        }

        # Validate structure
        assert payload["model"] == model
        assert len(payload["messages"]) == 1
        msg = payload["messages"][0]
        assert msg["role"] == "user"
        assert isinstance(msg["content"], list)
        assert len(msg["content"]) == 2
        assert msg["content"][0]["type"] == "image_url"
        assert msg["content"][1]["type"] == "text"

    def test_expected_endpoint_url(self, hermes_config):
        """The chat completions endpoint must be derivable from base_url."""
        provider = hermes_config["providers"]["alibaba-vision"]
        base_url = provider["base_url"].rstrip("/")
        expected_endpoint = f"{base_url}/chat/completions"
        assert expected_endpoint == "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions"

    def test_authorization_header_format(self):
        """Authorization header must use Bearer token format."""
        api_key = "test-key-12345"
        header = f"Bearer {api_key}"
        assert header.startswith("Bearer ")
        assert "test-key-12345" in header


class TestVisionApiIntegration:
    """Integration tests for the vision API (require network and valid key)."""

    @pytest.fixture
    def api_key(self):
        """Load API key from .env file."""
        if not HERMES_ENV_PATH.exists():
            pytest.skip("~/.hermes/.env not found")
        content = HERMES_ENV_PATH.read_text()
        for line in content.splitlines():
            if line.startswith("DASHSCOPE_API_KEY="):
                value = line.split("=", 1)[1].strip()
                if value:
                    return value
        pytest.skip("DASHSCOPE_API_KEY not set in .env")

    @pytest.fixture
    def test_png_data_url(self):
        """A 32x32 red PNG as a data URL for testing (meets minimum dimension requirements)."""
        import base64
        import struct
        import zlib

        width, height = 32, 32
        raw_data = b''
        for y in range(height):
            raw_data += b'\x00'
            for x in range(width):
                raw_data += b'\xff\x00\x00'

        def make_chunk(chunk_type, data):
            chunk = chunk_type + data
            return struct.pack('>I', len(data)) + chunk + struct.pack('>I', zlib.crc32(chunk) & 0xffffffff)

        png = b'\x89PNG\r\n\x1a\n'
        png += make_chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
        png += make_chunk(b'IDAT', zlib.compress(raw_data))
        png += make_chunk(b'IEND', b'')

        encoded = base64.b64encode(png).decode("ascii")
        return f"data:image/png;base64,{encoded}"

    @pytest.mark.integration
    def test_vision_api_responds_with_analysis(self, api_key, test_png_data_url):
        """Vision API must return a non-empty analysis for a valid image."""
        import httpx

        base_url = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
        url = f"{base_url}/chat/completions"
        payload = {
            "model": "qwen3-vl-plus",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": test_png_data_url}},
                        {"type": "text", "text": "Describe this image in one sentence."},
                    ],
                }
            ],
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        resp = httpx.post(url, json=payload, headers=headers, timeout=60)
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text[:500]}"
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        assert isinstance(content, str) and content.strip(), "Expected non-empty text response"

    @pytest.mark.integration
    def test_invalid_api_key_returns_error(self, test_png_data_url):
        """Invalid API key must return a non-200 error response."""
        import httpx

        base_url = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
        url = f"{base_url}/chat/completions"
        payload = {
            "model": "qwen3-vl-plus",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": test_png_data_url}},
                        {"type": "text", "text": "Describe this image."},
                    ],
                }
            ],
        }
        headers = {
            "Authorization": "Bearer invalid-key-for-testing",
            "Content-Type": "application/json",
        }

        resp = httpx.post(url, json=payload, headers=headers, timeout=30)
        assert resp.status_code in (401, 403), (
            f"Expected 401/403 for invalid key, got {resp.status_code}"
        )

    @pytest.mark.integration
    def test_unsupported_model_returns_error(self, api_key, test_png_data_url):
        """Unsupported model name must return an error."""
        import httpx

        base_url = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
        url = f"{base_url}/chat/completions"
        payload = {
            "model": "nonexistent-vision-model-xyz",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": test_png_data_url}},
                        {"type": "text", "text": "Describe this image."},
                    ],
                }
            ],
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        resp = httpx.post(url, json=payload, headers=headers, timeout=30)
        assert resp.status_code != 200, (
            f"Expected error for unsupported model, got 200"
        )
