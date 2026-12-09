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
    service_port: int = field(default_factory=lambda: int(os.getenv("SERVICE_PORT", "8000")))

    # Rate limiting (per client IP, in-memory)
    rate_max: int = field(default_factory=lambda: int(os.getenv("RATE_MAX", "30")))
    rate_window_seconds: int = field(
        default_factory=lambda: int(os.getenv("RATE_WINDOW_SECONDS", "300"))
    )


settings = Settings()
