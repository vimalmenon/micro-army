import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    atlas_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "ATLAS_SVC_URL", "http://atlas.microservices.svc.cluster.local:8000"
        )
    )
    clio_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "CLIO_SVC_URL", "http://clio.microservices.svc.cluster.local:8000"
        )
    )
    dashscope_api_key: str = field(default_factory=lambda: os.getenv("DASHSCOPE_API_KEY", ""))
    dashscope_base_url: str = field(
        default_factory=lambda: os.getenv(
            "DASHSCOPE_BASE_URL", "https://dashscope-intl.aliyuncs.com"
        )
    )
    vision_model: str = field(default_factory=lambda: os.getenv("VISION_MODEL", "qwen-vl-max"))
    service_port: int = field(default_factory=lambda: int(os.getenv("SERVICE_PORT", "8000")))

    # Screenshot capture limits
    navigation_timeout_ms: int = field(
        default_factory=lambda: int(os.getenv("NAVIGATION_TIMEOUT_MS", "30000"))
    )
    max_png_bytes: int = field(
        default_factory=lambda: int(os.getenv("MAX_PNG_BYTES", str(20 * 1024 * 1024)))
    )

    # Rate limiting (per client IP, in-memory)
    rate_max: int = field(default_factory=lambda: int(os.getenv("RATE_MAX", "5")))
    rate_window_seconds: int = field(
        default_factory=lambda: int(os.getenv("RATE_WINDOW_SECONDS", "300"))
    )


settings = Settings()
