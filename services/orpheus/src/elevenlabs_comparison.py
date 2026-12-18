"""Quota-aware ElevenLabs client for text-to-speech comparisons."""

import logging
import os

import httpx
from models import TTSResult

ELEVENLABS_QUOTA_CHARACTERS = 30_000
ELEVENLABS_BASE_URL = "https://api.elevenlabs.io"
DEFAULT_VOICE_ID = "21m00Tcm4TlvDq8ikWAM"

logger = logging.getLogger(__name__)


class ElevenLabsComparisonClient:
    """Track a per-instance character budget for sequential synthesis calls."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        voice_id: str = DEFAULT_VOICE_ID,
        base_url: str = ELEVENLABS_BASE_URL,
        quota_characters: int = ELEVENLABS_QUOTA_CHARACTERS,
        timeout: float = 30.0,
    ) -> None:
        self._api_key = api_key or os.getenv("ELEVENLABS_API_KEY", "")
        self.voice_id = voice_id
        self.base_url = base_url
        self.quota_characters = quota_characters
        self.remaining_characters = quota_characters
        self.timeout = timeout

    @property
    def remaining_quota(self) -> int:
        return self.remaining_characters

    @staticmethod
    def _failed_result(status: str) -> TTSResult:
        return TTSResult(audio=b"", duration_seconds=0.0, byte_length=0, status=status)

    def _redact(self, message: str) -> str:
        return message.replace(self._api_key, "[redacted]") if self._api_key else message

    async def synthesize(self, text: str) -> TTSResult:
        """Synthesize text, charging the local quota only when audio is returned."""
        characters = len(text)
        if characters > self.remaining_characters:
            logger.error(
                "ElevenLabs quota exceeded: requested=%d remaining=%d",
                characters,
                self.remaining_characters,
            )
            return self._failed_result("quota_exceeded")

        url = f'{self.base_url.rstrip("/")}/v1/text-to-speech/{self.voice_id}'
        payload = {"text": text, "model_id": "eleven_multilingual_v2"}
        headers = {"xi-api-key": self._api_key, "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(url, headers=headers, json=payload)

            if 400 <= resp.status_code < 500:
                logger.error(
                    "ElevenLabs upstream error: provider=elevenlabs status=%s error_type=http_%s message=%s",
                    resp.status_code,
                    resp.status_code,
                    self._redact(getattr(resp, "text", ""))[:200],
                )
                return self._failed_result(f"error_{resp.status_code}")
            if resp.status_code != 200 or not resp.content:
                logger.error(
                    "ElevenLabs upstream error: provider=elevenlabs status=%s error_type=unexpected_response message=%s",
                    resp.status_code,
                    self._redact(getattr(resp, "text", ""))[:200],
                )
                return self._failed_result("error")

            audio = resp.content
            self.remaining_characters -= characters
            logger.info(
                "ElevenLabs synthesis ok: provider=elevenlabs characters=%d remaining_quota=%d",
                characters,
                self.remaining_characters,
            )
            return TTSResult(
                audio=audio, duration_seconds=0.0, byte_length=len(audio), status="ok"
            )
        except Exception as exc:
            logger.error(
                "ElevenLabs upstream error: provider=elevenlabs error_type=%s message=%s",
                type(exc).__name__,
                self._redact(str(exc)),
            )
            return self._failed_result("error")


def build_elevenlabs_comparison_client(**kwargs) -> ElevenLabsComparisonClient:
    """Build an ElevenLabs client for text-to-speech comparisons."""
    return ElevenLabsComparisonClient(**kwargs)


build_elevenlabs_client = build_elevenlabs_comparison_client
