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
    # --- Loki (log aggregation) ---
    loki_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "LOKI_SVC_URL", "http://loki.loki.svc.cluster.local:3100"
        )
    )
    log_lookback: str = field(default_factory=lambda: os.getenv("LOG_LOOKBACK", "1h"))
    log_limit: int = field(default_factory=lambda: int(os.getenv("LOG_LIMIT", "50")))
    # --- Cognito Auth (admin group gate) ---
    cognito_user_pool_id: str = field(default_factory=lambda: os.getenv("COGNITO_USER_POOL_ID", ""))
    cognito_app_client_id: str = field(default_factory=lambda: os.getenv("COGNITO_APP_CLIENT_ID", ""))
    cognito_region: str = field(default_factory=lambda: os.getenv("COGNITO_REGION", "us-east-1"))
    cognito_admin_group_name: str = field(default_factory=lambda: os.getenv("COGNITO_ADMIN_GROUP_NAME", "Admin"))
    # --- Product Owner (AI-PO) ---
    linear_api_key: str = field(default_factory=lambda: os.getenv("LINEAR_API_KEY", ""))
    clio_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "CLIO_SVC_URL", "http://clio.microservices.svc.cluster.local:8000"
        )
    )
    # --- YouTube script writer ---
    google_search_api_key: str = field(default_factory=lambda: os.getenv("GOOGLE_SEARCH_API_KEY", ""))
    google_search_cx: str = field(default_factory=lambda: os.getenv("GOOGLE_SEARCH_CX", ""))
    google_search_base_url: str = field(
        default_factory=lambda: os.getenv(
            "GOOGLE_SEARCH_BASE_URL", "https://www.googleapis.com/customsearch/v1"
        )
    )
    # --- Prometheus (metrics) + anomaly detection ---
    prometheus_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "PROMETHEUS_SVC_URL",
            "http://prometheus-kube-prometheus-prometheus.monitoring.svc.cluster.local:9090",
        )
    )
    grafana_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "GRAFANA_SVC_URL", "http://prometheus-grafana.monitoring.svc.cluster.local"
        )
    )
    baseline_lookback: str = field(default_factory=lambda: os.getenv("BASELINE_LOOKBACK", "24h"))
    baseline_step: str = field(default_factory=lambda: os.getenv("BASELINE_STEP", "5m"))
    z_threshold: float = field(default_factory=lambda: float(os.getenv("Z_THRESHOLD", "3.5")))


settings = Settings()
