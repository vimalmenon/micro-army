"""Pydantic models for orpheus — video metadata, scheduling, and YouTube Data API."""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, Literal, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _now() -> str:
    """Return the current UTC time as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


GROOMING_STATE = "Grooming"


def compute_grooming_timestamps(
    previous_state: str | None,
    new_state: str,
    grooming_started_at: str | None,
    grooming_completed_at: str | None,
) -> dict[str, str]:
    """Return timestamp updates for transitions into or out of Grooming."""
    if previous_state == GROOMING_STATE:
        if new_state != GROOMING_STATE:
            return {"grooming_completed_at": _now()}
    elif new_state == GROOMING_STATE and grooming_started_at is None:
        return {"grooming_started_at": _now()}
    return {}


# ─── Request models ─────────────────────────────


class CreateVideoRequest(BaseModel):
    """Create a new video metadata entry (not yet uploaded to YouTube)."""

    id: str = Field(
        ..., min_length=1, max_length=128, description="URL-safe internal ID"
    )
    title: str = Field(..., min_length=1, max_length=256)
    description: str = Field(default="", description="YouTube video description")
    tags: list[str] = Field(default_factory=list, max_length=50)
    category_id: str = Field(default="22", description="YouTube category ID")
    privacy_status: str = Field(
        default="private", pattern=r"^(public|unlisted|private)$"
    )
    s3_key: str = Field(default="", description="S3 key of the video file")
    thumbnail_s3_key: str = Field(
        default="", description="S3 key of the thumbnail image"
    )


class UpdateVideoRequest(BaseModel):
    """Partial update — only provided fields are changed."""

    title: str | None = Field(None, min_length=1, max_length=256)
    description: str | None = None
    tags: list[str] | None = Field(None, max_length=50)
    category_id: str | None = None
    privacy_status: str | None = Field(None, pattern=r"^(public|unlisted|private)$")
    s3_key: str | None = None
    thumbnail_s3_key: str | None = None


class ScheduleVideoRequest(BaseModel):
    """Set the scheduled upload time for a video."""

    scheduled_at: str = Field(..., description="ISO datetime for scheduled upload")


# ─── YouTube API request models ─────────────────


class YouTubeUploadRequest(BaseModel):
    """Upload a video to YouTube from an S3 key."""

    s3_key: str = Field(..., description="S3 key of the video file")
    title: str = Field(
        ...,
        min_length=1,
        max_length=100,
        description="YouTube video title (max 100 chars)",
    )
    description: str = Field(default="")
    tags: list[str] = Field(default_factory=list, max_length=50)
    category_id: str = Field(default="22")
    privacy_status: str = Field(
        default="private", pattern=r"^(public|unlisted|private)$"
    )
    scheduled_at: str | None = Field(
        None, description="ISO datetime for scheduled publishing"
    )


class YouTubeMetadataUpdateRequest(BaseModel):
    """Update YouTube video metadata."""

    title: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = None
    tags: list[str] | None = Field(None, max_length=50)
    category_id: str | None = None


class YouTubeThumbnailUpdateRequest(BaseModel):
    """Set a custom thumbnail from an S3 key."""

    s3_key: str = Field(..., description="S3 key of the thumbnail image")


class YouTubeCommentRequest(BaseModel):
    """Post a comment on a video."""

    text: str = Field(..., min_length=1, max_length=5000)


# ─── Response models ────────────────────────────


class HealthResponse(BaseModel):
    status: str = "ok"
    service: str = "orpheus"


class VideoResponse(BaseModel):
    """Full video record as stored in DynamoDB."""

    app: str = "youtube"
    id: str
    title: str
    description: str
    tags: list[str] = []
    category_id: str = "22"
    privacy_status: str = "private"
    status: str = "draft"
    youtube_id: str = ""
    s3_key: str = ""
    thumbnail_s3_key: str = ""
    scheduled_at: str = ""
    error_message: str = ""
    created_at: str = ""
    updated_at: str = ""

    @classmethod
    def from_dynamo(cls, item: dict[str, Any]) -> VideoResponse:
        return cls(
            app=item.get("app", "youtube"),
            id=item.get("id", ""),
            title=item.get("title", ""),
            description=item.get("description", ""),
            tags=item.get("tags", []),
            category_id=item.get("category_id", "22"),
            privacy_status=item.get("privacy_status", "private"),
            status=item.get("status", "draft"),
            youtube_id=item.get("youtube_id", ""),
            s3_key=item.get("s3_key", ""),
            thumbnail_s3_key=item.get("thumbnail_s3_key", ""),
            scheduled_at=item.get("scheduled_at", ""),
            error_message=item.get("error_message", ""),
            created_at=item.get("created_at", ""),
            updated_at=item.get("updated_at", ""),
        )


class VideoListResponse(BaseModel):
    videos: list[VideoResponse]
    count: int


class DeleteResponse(BaseModel):
    deleted: bool
    id: str


class UploadResponse(BaseModel):
    success: bool
    youtube_id: str = ""
    video_url: str = ""
    message: str = ""


# ─── YouTube API response models ────────────────


class YouTubeChannelResponse(BaseModel):
    id: str
    title: str
    description: str = ""
    custom_url: str = ""
    published_at: str = ""
    country: str = ""
    thumbnail_url: str = ""
    subscriber_count: int = 0
    video_count: int = 0
    view_count: int = 0
    privacy_status: str = ""


class YouTubeVideoDetail(BaseModel):
    video_id: str
    title: str = ""
    description: str = ""
    tags: list[str] = []
    category_id: str = ""
    published_at: str = ""
    channel_id: str = ""
    channel_title: str = ""
    views: int = 0
    likes: int = 0
    comments: int = 0
    privacy_status: str = ""
    embeddable: bool = True
    license: str = ""


class YouTubeVideoStats(BaseModel):
    video_id: str
    views: int = 0
    likes: int = 0
    comments: int = 0


class YouTubeVideoListItem(BaseModel):
    video_id: str
    title: str = ""
    description: str = ""
    published_at: str = ""
    channel_id: str = ""
    thumbnails: dict[str, Any] = {}


class YouTubePlaylistItem(BaseModel):
    playlist_id: str
    title: str = ""
    description: str = ""
    item_count: int = 0
    published_at: str = ""
    thumbnails: dict[str, Any] = {}


class YouTubeTranscriptEntry(BaseModel):
    text: str
    start: float = 0.0
    duration: float = 0.0


class PublishVideoRequest(BaseModel):
    privacy_status: str = Field("public", pattern=r"^(public|unlisted|private)$")


class ContentStatusResponse(BaseModel):
    total: int = 0
    by_status: dict[str, int] = {}
    statuses: list[str] = []


class ReportResponse(BaseModel):
    """Report response with optional duration statistics (None when degraded)."""

    median_grooming_duration: Optional[float] = None
    mean_grooming_duration: Optional[float] = None
    median_cycle_duration: Optional[float] = None
    mean_cycle_duration: Optional[float] = None


ReportDurationResponse = ReportResponse
DurationReportResponse = ReportResponse


TtsProvider = Literal["azure", "kokoro"]
DEFAULT_KOKORO_BASE_URL = "http://kokoro.microservices.svc.cluster.local:8880"


class SpeechRequest(BaseModel):
    """OpenAI-compatible speech request shared by all providers."""

    model_config = ConfigDict(extra="forbid")

    model: str = Field(default="tts-1", min_length=1, description="Provider model name")
    input: str = Field(..., min_length=1, description="Text to synthesize")
    voice: str = Field(default="alloy", min_length=1, description="Provider voice id")
    response_format: str = Field(
        default="mp3", pattern=r"^(mp3|opus|aac|flac|wav|pcm)$"
    )

    @field_validator("input")
    @classmethod
    def reject_blank_input(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("input must not be blank")
        return value


class TtsSettings(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, validate_default=True
    )

    provider: TtsProvider = Field(
        default_factory=lambda: os.getenv("TTS_PROVIDER", "kokoro")
    )
    azure_speech_key: str = Field(
        default_factory=lambda: os.getenv("AZURE_SPEECH_KEY", ""), repr=False
    )
    azure_speech_region: str = Field(
        default_factory=lambda: os.getenv("AZURE_SPEECH_REGION", "")
    )
    kokoro_base_url: str = Field(
        default_factory=lambda: os.getenv("KOKORO_BASE_URL", DEFAULT_KOKORO_BASE_URL)
    )

    @field_validator("provider", mode="before")
    @classmethod
    def normalize_provider(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        provider = value.strip().lower()
        return {
            "azure_speech": "azure",
            "azure-speech": "azure",
            "kokoro_tts": "kokoro",
            "kokoro-tts": "kokoro",
        }.get(provider, provider)

    @field_validator("kokoro_base_url")
    @classmethod
    def normalize_kokoro_base_url(cls, value: str) -> str:
        value = value.rstrip("/")
        if value:
            parts = urlparse(value)
            if parts.scheme not in ("http", "https") or not parts.netloc:
                raise ValueError("kokoro_base_url must be an http(s) URL")
        return value

    @property
    def base_url(self) -> str:
        if self.provider == "azure":
            if not self.azure_speech_region:
                return ""
            return f"https://{self.azure_speech_region}.tts.speech.microsoft.com"
        return self.kokoro_base_url

    @property
    def api_key(self) -> str:
        return self.azure_speech_key if self.provider == "azure" else ""

    @property
    def is_configured(self) -> bool:
        if self.provider == "azure":
            return bool(self.azure_speech_key and self.azure_speech_region)
        return bool(self.kokoro_base_url)

    @property
    def speech_endpoint(self) -> str:
        base = self.base_url.rstrip("/")
        if not base:
            return ""
        if base.endswith("/v1"):
            return f"{base}/audio/speech"
        return f"{base}/v1/audio/speech"

    def build_speech_request(
        self,
        text: str,
        *,
        model: str = "tts-1",
        voice: str = "alloy",
        response_format: str = "mp3",
    ) -> SpeechRequest:
        return SpeechRequest(
            model=model, input=text, voice=voice, response_format=response_format
        )

    def speech_payload(
        self,
        text: str,
        *,
        model: str = "tts-1",
        voice: str = "alloy",
        response_format: str = "mp3",
    ) -> dict[str, Any]:
        return self.build_speech_request(
            text, model=model, voice=voice, response_format=response_format
        ).model_dump()

    @classmethod
    def from_infisical(cls, secrets: Mapping[str, str]) -> TtsSettings:
        """Use only Infisical-managed secrets injected by the cluster or passed in.

        Never read secrets from git or Telegram or use hardcoded secret defaults.
        """

        def first_value(*keys: str, default: str = "") -> str:
            for key in keys:
                value = secrets.get(key)
                if value and value.strip():
                    return value
            return default

        return cls(
            provider=first_value(
                "TTS_PROVIDER", "provider", "tts_provider", default="kokoro"
            ),
            azure_speech_key=first_value("AZURE_SPEECH_KEY", "azure_speech_key"),
            azure_speech_region=first_value(
                "AZURE_SPEECH_REGION", "azure_speech_region"
            ),
            kokoro_base_url=first_value(
                "KOKORO_BASE_URL", "kokoro_base_url", default=DEFAULT_KOKORO_BASE_URL
            ),
        )

    @classmethod
    def from_env(cls) -> TtsSettings:
        """Read environment variables injected by Infisical-managed cluster secrets."""
        return cls()


# ─── Narration models ─────────────────────────


class NarrationRequest(BaseModel):
    """Request to synthesize narration."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(..., min_length=1, description="Text to narrate")
    voice: str | None = None

    @field_validator("text")
    @classmethod
    def reject_blank_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("text must not be blank")
        return value


class NarrationResponse(BaseModel):
    """Synthesized narration or a fail-soft error."""

    success: bool
    audio_base64: str | None = None
    content_type: str | None = None
    error: str | None = None


TTSSettings = TtsSettings


class MeasuredCost(BaseModel):
    """Measured billing details for a text-to-speech response."""

    character_count: int = Field(
        ..., ge=0, description="Measured character count billed"
    )
    billed_cost: float = Field(..., ge=0, description="Billed cost in USD")
    audio_format: str = Field(
        ..., min_length=1, description="Returned audio format (e.g. mp3, wav)"
    )
    created_at: str = Field(..., description="ISO 8601 creation timestamp")
    updated_at: str = Field(..., description="ISO 8601 update timestamp")

    @field_validator("created_at", "updated_at")
    @classmethod
    def validate_iso_timestamps(cls, value: str) -> str:
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (ValueError, TypeError) as exc:
            raise ValueError("must be an ISO 8601 timestamp") from exc
        return value


TtsMeasurement = MeasuredCost
CostMeasurement = MeasuredCost
MeasuredCostResponse = MeasuredCost


SCRIPT_60S: str = (
    "Complete Automate is a self-hosted automation platform that runs on a "
    "Kubernetes cluster in a homelab. It is organized as a set of "
    "microservices, with each service responsible for a particular task. "
    "The services run in containers, and Kubernetes schedules those "
    "containers on the machines that make up the cluster. When a container "
    "stops unexpectedly, the cluster can start a replacement. Services "
    "can communicate over the cluster network without needing to know "
    "which machine is running each container. Configuration can be kept "
    "separate from the container images, so a service can be updated "
    "without rebuilding the rest of the platform. The homelab provides "
    "a place to run routine workflows and observe how the system behaves "
    "as services are deployed, updated, or restarted. The homelab operator "
    "manages the cluster and decides which services to expose outside it."
)


class TTSRequest(BaseModel):
    """Request to synthesize a script with a specific TTS provider."""

    model_config = ConfigDict(extra="forbid")

    provider: TtsProvider = Field(..., description="TTS provider to use (azure|kokoro)")
    script: str = Field(..., min_length=1, description="Script text to synthesize")

    @field_validator("script")
    @classmethod
    def reject_blank_script(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("script must not be blank")
        return value


class TTSResult(BaseModel):
    """Result of a text-to-speech synthesis call."""

    model_config = ConfigDict(extra="forbid")

    audio: bytes = Field(..., description="Synthesized audio bytes")
    duration_seconds: float = Field(
        ..., ge=0, description="Measured audio duration in seconds"
    )
    byte_length: int = Field(..., ge=0, description="Audio byte length")
    status: str = Field(default="ok", description="Synthesis status (ok|error)")
