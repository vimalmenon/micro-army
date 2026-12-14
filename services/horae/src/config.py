import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    clio_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "CLIO_SVC_URL", "http://clio.microservices.svc.cluster.local:8000"
        )
    )
    hermes_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "HERMES_SVC_URL", "http://hermes.microservices.svc.cluster.local:8000"
        )
    )
    iris_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "IRIS_SVC_URL", "http://iris.microservices.svc.cluster.local:8000"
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
    api_key: str = field(default_factory=lambda: os.getenv("HORAE_API_KEY", ""))


settings = Settings()
