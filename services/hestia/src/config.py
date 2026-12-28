import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    rag_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "RAG_SVC_URL",
            "http://rag-orchestrator.microservices.svc.cluster.local:8000",
        )
    )
    # Feature flag gating the rag-orchestrator cutover (COM-811). When false
    # Hestia refuses RAG calls instead of routing them to rag-orchestrator.
    rag_orchestrator_enabled: bool = field(
        default_factory=lambda: os.getenv("RAG_ORCHESTRATOR_ENABLED", "true")
        .strip()
        .lower()
        in ("1", "true", "yes", "on")
    )
    dynamo_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "DYNAMO_SVC_URL", "http://clio.microservices.svc.cluster.local:8000"
        )
    )
    pythia_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "PYTHIA_SVC_URL", "http://pythia.microservices.svc.cluster.local:8000"
        )
    )
    athena_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "ATHENA_SVC_URL", "http://athena.athena.svc.cluster.local:8000"
        )
    )
    kokoro_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "KOKORO_SVC_URL", "http://kokoro.microservices.svc.cluster.local:8880"
        )
    )
    max_articles: int = field(
        default_factory=lambda: int(os.getenv("MAX_ARTICLES", "3"))
    )
    # History truncation limits for Sophia conversation context.
    history_max_turns: int = field(
        default_factory=lambda: int(os.getenv("HISTORY_MAX_TURNS", "8"))
    )
    history_max_chars: int = field(
        default_factory=lambda: int(os.getenv("HISTORY_MAX_CHARS", "8000"))
    )
    history_max_chars_per_turn: int = field(
        default_factory=lambda: int(os.getenv("HISTORY_MAX_CHARS_PER_TURN", "2000"))
    )
    loki_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "LOKI_SVC_URL", "http://loki.loki.svc.cluster.local:3100"
        )
    )
    log_lookback: str = field(default_factory=lambda: os.getenv("LOG_LOOKBACK", "1h"))
    log_limit: int = field(default_factory=lambda: int(os.getenv("LOG_LIMIT", "50")))
    linear_api_key: str = field(default_factory=lambda: os.getenv("LINEAR_API_KEY", ""))
    issue_store: str = field(default_factory=lambda: os.getenv("ISSUE_STORE", "linear"))
    mnemosyne_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "MNEMOSYNE_SVC_URL",
            "http://mnemosyne.microservices.svc.cluster.local:8000",
        )
    )
    mnemosyne_api_key: str = field(
        default_factory=lambda: os.getenv("MNEMOSYNE_API_KEY", "")
    )
    mnemosyne_qa_api_key: str = field(
        default_factory=lambda: os.getenv("MNEMOSYNE_QA_API_KEY", "")
    )
    # Optional label filter for the board read (grooming pass and friends): when
    # set, only issues carrying this label are fetched, so a sweep runs in
    # seconds instead of walking the whole ~4.3k-story board. Empty = whole board.
    groom_scope_label: str = field(
        default_factory=lambda: os.getenv("GROOM_SCOPE_LABEL", "").strip()
    )
    classify_batch: int = field(
        default_factory=lambda: int(os.getenv("CLASSIFY_BATCH", "40"))
    )
    rollup_stale_after_minutes: int = field(
        default_factory=lambda: int(os.getenv("ROLLUP_STALE_AFTER_MINUTES", "15"))
    )
    story_default_assignee_email: str = field(
        default_factory=lambda: os.getenv(
            "STORY_DEFAULT_ASSIGNEE_EMAIL", "vimal.webs@gmail.com"
        )
    )
    clio_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "CLIO_SVC_URL", "http://clio.microservices.svc.cluster.local:8000"
        )
    )
    code_analysis_cache_dir: str = field(
        default_factory=lambda: os.getenv(
            "CODE_ANALYSIS_CACHE_DIR", "/var/cache/code-analysis"
        )
    )
    database_url: str = field(
        default_factory=lambda: os.getenv("HESTIA_DATABASE_URL", "")
    )
    vapid_subject: str = field(
        default_factory=lambda: os.getenv(
            "VAPID_SUBJECT", "mailto:vimal.webs@gmail.com"
        )
    )
    deepseek_api_key: str = field(
        default_factory=lambda: os.getenv("DEEPSEEK_API_KEY", "")
    )
    deepseek_search_base_url: str = field(
        default_factory=lambda: os.getenv(
            "DEEPSEEK_SEARCH_BASE_URL", "https://api.deepseek.com/v1/tools/search"
        )
    )
    prometheus_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "PROMETHEUS_SVC_URL",
            "http://prometheus-kube-prometheus-prometheus.monitoring.svc.cluster.local:9090",
        )
    )
    hermes_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "HERMES_SVC_URL", "http://hermes.microservices.svc.cluster.local:8000"
        )
    )
    notifications_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "NOTIFICATIONS_SVC_URL",
            "http://notifications.microservices.svc.cluster.local:8000",
        )
    )
    argus_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "ARGUS_SVC_URL", "http://argus.microservices.svc.cluster.local:8000"
        )
    )
    horae_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "HORAE_SVC_URL", "http://horae.microservices.svc.cluster.local:8000"
        )
    )
    horae_api_key: str = field(default_factory=lambda: os.getenv("HORAE_API_KEY", ""))
    dashscope_api_key: str = field(
        default_factory=lambda: os.getenv("DASHSCOPE_API_KEY", "")
    )
    dashscope_base_url: str = field(
        default_factory=lambda: os.getenv(
            "DASHSCOPE_BASE_URL",
            "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        )
    )
    dashscope_vision_model: str = field(
        default_factory=lambda: os.getenv("DASHSCOPE_VISION_MODEL", "qwen3-vl-plus")
    )
    dashscope_vision_timeout_seconds: float = field(
        default_factory=lambda: float(
            os.getenv("DASHSCOPE_VISION_TIMEOUT_SECONDS", "30")
        )
    )
    # Budget for the agent-lessons / kill-switch clio lookup during prompt
    # injection (COM-30). With clio on local PostgreSQL (COM-25/COM-29) the
    # 230ms cross-region DynamoDB latency is gone, so the tight 0.5s default is
    # kept instead of bumping to 2s. Override via env if latency changes.
    prompt_lookup_timeout: float = field(
        default_factory=lambda: float(
            os.getenv("PROMPT_LOOKUP_TIMEOUT_SECONDS", "0.5")
        )
    )
    # Comma-separated agent ids for the daily self-improvement digest (COM-43).
    # Empty = process all enabled agents from the role catalog.
    agent_self_improvement_agents: str = field(
        default_factory=lambda: os.getenv("AGENT_SELF_IMPROVEMENT_AGENTS", "")
    )
    # Upgrade the 11 legacy agents into the configurable registry on startup
    # (COM-37). Idempotent and fail-soft; disable with env=false.
    agent_registry_migrate_on_startup: bool = field(
        default_factory=lambda: os.getenv(
            "AGENT_REGISTRY_MIGRATE_ON_STARTUP", "true"
        )
        .strip()
        .lower()
        in ("1", "true", "yes", "on")
    )
    grafana_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "GRAFANA_SVC_URL", "http://prometheus-grafana.monitoring.svc.cluster.local"
        )
    )
    baseline_lookback: str = field(
        default_factory=lambda: os.getenv("BASELINE_LOOKBACK", "24h")
    )
    baseline_step: str = field(default_factory=lambda: os.getenv("BASELINE_STEP", "5m"))
    self_health_error_rate_critical: float = field(
        default_factory=lambda: float(
            os.getenv("SELF_HEALTH_ERROR_RATE_CRITICAL", "0.5")
        )
    )
    self_health_error_rate_warn: float = field(
        default_factory=lambda: float(os.getenv("SELF_HEALTH_ERROR_RATE_WARN", "0.25"))
    )
    self_health_latency_critical_ms: float = field(
        default_factory=lambda: float(
            os.getenv("SELF_HEALTH_LATENCY_CRITICAL_MS", "2000")
        )
    )
    self_health_latency_warn_ms: float = field(
        default_factory=lambda: float(os.getenv("SELF_HEALTH_LATENCY_WARN_MS", "500"))
    )
    self_health_uptime_critical_seconds: int = field(
        default_factory=lambda: int(
            os.getenv("SELF_HEALTH_UPTIME_CRITICAL_SECONDS", "30")
        )
    )
    self_health_uptime_warn_seconds: int = field(
        default_factory=lambda: int(os.getenv("SELF_HEALTH_UPTIME_WARN_SECONDS", "300"))
    )
    z_threshold: float = field(
        default_factory=lambda: float(os.getenv("Z_THRESHOLD", "3.5"))
    )
    # Admin dashboard self-monitoring (COM-246/247)
    self_monitor_enabled: bool = field(
        default_factory=lambda: os.getenv("SELF_MONITOR_ENABLED", "true")
        .strip()
        .lower()
        in ("1", "true", "yes", "on")
    )
    self_monitor_state_id: str = field(
        default_factory=lambda: os.getenv(
            "SELF_MONITOR_STATE_ID", "self-health-degraded"
        )
    )
    self_monitor_notify_recovered: bool = field(
        default_factory=lambda: os.getenv("SELF_MONITOR_NOTIFY_RECOVERED", "true")
        .strip()
        .lower()
        in ("1", "true", "yes", "on")
    )
    health_probe_enabled: bool = field(
        default_factory=lambda: os.getenv("HEALTH_PROBE_ENABLED", "true")
        .strip()
        .lower()
        in ("1", "true", "yes", "on")
    )
    health_probe_interval_seconds: int = field(
        default_factory=lambda: int(os.getenv("HEALTH_PROBE_INTERVAL_SECONDS", "60"))
    )
    service_port: int = field(
        default_factory=lambda: int(os.getenv("SERVICE_PORT", "8000"))
    )
    api_key: str = field(default_factory=lambda: os.getenv("API_KEY", ""))
    # --- Cognito Auth (Google sign-in, admin group gate) ---
    cognito_user_pool_id: str = field(
        default_factory=lambda: os.getenv("COGNITO_USER_POOL_ID", "")
    )
    cognito_app_client_id: str = field(
        default_factory=lambda: os.getenv("COGNITO_APP_CLIENT_ID", "")
    )
    cognito_region: str = field(
        default_factory=lambda: os.getenv("COGNITO_REGION", "us-east-1")
    )
    cognito_admin_group_name: str = field(
        default_factory=lambda: os.getenv("COGNITO_ADMIN_GROUP_NAME", "Admin")
    )
    infisical_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "INFISICAL_SVC_URL",
            "http://infisical.secrets.svc.cluster.local",
        )
    )
    infisical_identity_id: str = field(
        default_factory=lambda: os.getenv(
            "INFISICAL_IDENTITY_ID",
            "0aad2048-8669-46fa-803e-80f8b4bfbb77",
        )
    )
    infisical_project_id: str = field(
        default_factory=lambda: os.getenv(
            "INFISICAL_PROJECT_ID",
            "610fb19d-54fa-4bed-80a9-5a644b88f2dd",
        )
    )
    infisical_environment: str = field(
        default_factory=lambda: os.getenv("INFISICAL_ENVIRONMENT", "prod")
    )
    infisical_service_account: str = field(
        default_factory=lambda: os.getenv(
            "INFISICAL_SERVICE_ACCOUNT", "infisical-service-account"
        )
    )
    infisical_service_account_namespace: str = field(
        default_factory=lambda: os.getenv(
            "INFISICAL_SERVICE_ACCOUNT_NAMESPACE", "microservices"
        )
    )
    linear_import_sleep: float = field(
        default_factory=lambda: float(os.getenv("LINEAR_IMPORT_SLEEP", "0.2"))
    )
    linear_import_retry_backoff: float = field(
        default_factory=lambda: float(os.getenv("LINEAR_IMPORT_RETRY_BACKOFF", "1.0"))
    )


settings = Settings()
