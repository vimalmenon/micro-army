import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    athena_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "ATHENA_SVC_URL", "http://athena.microservices.svc.cluster.local:8000"
        )
    )
    pythia_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "PYTHIA_SVC_URL", "http://pythia.microservices.svc.cluster.local:8000"
        )
    )
    max_articles: int = field(default_factory=lambda: int(os.getenv("MAX_ARTICLES", "3")))
    service_port: int = field(default_factory=lambda: int(os.getenv("SERVICE_PORT", "8000")))


settings = Settings()
