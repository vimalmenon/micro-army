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
    hestia_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "HESTIA_SVC_URL", "http://hestia.microservices.svc.cluster.local:8000"
        )
    )
    hestia_api_key: str = field(default_factory=lambda: os.getenv("HESTIA_API_KEY", ""))
    service_port: int = field(
        default_factory=lambda: int(os.getenv("SERVICE_PORT", "8000"))
    )

    # Rate limiting (per client IP, in-memory)
    rate_max: int = field(default_factory=lambda: int(os.getenv("RATE_MAX", "30")))
    rate_window_seconds: int = field(
        default_factory=lambda: int(os.getenv("RATE_WINDOW_SECONDS", "300"))
    )

    capture_namespace: str = field(
        default_factory=lambda: os.getenv("CAPTURE_NAMESPACE", "microservices")
    )
    capture_image: str = field(
        default_factory=lambda: os.getenv(
            "CAPTURE_IMAGE", "ghcr.io/vimalmenon/micro-army/capture:latest"
        )
    )
    capture_active_deadline_seconds: int = field(
        default_factory=lambda: int(os.getenv("CAPTURE_ACTIVE_DEADLINE_SECONDS", "600"))
    )
    argus_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "ARGUS_SVC_URL", "http://argus.microservices.svc.cluster.local:8000"
        )
    )
    kubernetes_api: str = field(
        default_factory=lambda: os.getenv(
            "KUBERNETES_API", "https://kubernetes.default.svc"
        )
    )
    kubernetes_token_path: str = field(
        default_factory=lambda: os.getenv(
            "KUBERNETES_TOKEN_PATH",
            "/var/run/secrets/kubernetes.io/serviceaccount/token",
        )
    )
    kubernetes_ca_path: str = field(
        default_factory=lambda: os.getenv(
            "KUBERNETES_CA_PATH", "/var/run/secrets/kubernetes.io/serviceaccount/ca.crt"
        )
    )


settings = Settings()
