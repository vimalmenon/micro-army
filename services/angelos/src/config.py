import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    dynamo_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "DYNAMO_SVC_URL", "http://clio.microservices.svc.cluster.local:8000"
        )
    )
    iris_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "IRIS_SVC_URL", "http://iris.microservices.svc.cluster.local:8000"
        )
    )
    service_port: int = field(default_factory=lambda: int(os.getenv("SERVICE_PORT", "8000")))

    # Public contact-form abuse guard: max submissions per client IP per window.
    contact_rate_max: int = field(
        default_factory=lambda: int(os.getenv("CONTACT_RATE_MAX", "10"))
    )
    contact_rate_window_seconds: int = field(
        default_factory=lambda: int(os.getenv("CONTACT_RATE_WINDOW_SECONDS", "3600"))
    )


settings = Settings()
