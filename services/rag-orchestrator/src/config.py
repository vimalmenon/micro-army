import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    pythia_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "PYTHIA_SVC_URL", "http://pythia.microservices.svc.cluster.local:8000"
        )
    )
    athena_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "ATHENA_SVC_URL", "http://athena.microservices.svc.cluster.local:8000"
        )
    )
    clio_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "CLIO_SVC_URL", "http://clio.microservices.svc.cluster.local:8000"
        )
    )
    loki_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "LOKI_SVC_URL", "http://loki.loki.svc.cluster.local:3100"
        )
    )
    max_articles: int = field(
        default_factory=lambda: int(os.getenv("MAX_ARTICLES", "3"))
    )
    history_max_turns: int = field(
        default_factory=lambda: int(os.getenv("HISTORY_MAX_TURNS", "8"))
    )
    history_max_chars: int = field(
        default_factory=lambda: int(os.getenv("HISTORY_MAX_CHARS", "8000"))
    )
    history_max_chars_per_turn: int = field(
        default_factory=lambda: int(os.getenv("HISTORY_MAX_CHARS_PER_TURN", "2000"))
    )
    log_limit: int = field(default_factory=lambda: int(os.getenv("LOG_LIMIT", "50")))


settings = Settings()
