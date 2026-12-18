import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    db_path: str = field(
        default_factory=lambda: os.getenv("MNEMOSYNE_DB_PATH", "/data/mnemosyne.db")
    )
    service_port: int = field(
        default_factory=lambda: int(os.getenv("SERVICE_PORT", "8000"))
    )
    api_key: str = field(default_factory=lambda: os.getenv("API_KEY", ""))
    qa_api_key: str = field(
        default_factory=lambda: os.getenv("MNEMOSYNE_QA_API_KEY", "")
    )
    backup_dir: str = field(
        default_factory=lambda: os.getenv("MNEMOSYNE_BACKUP_DIR", "/data/backups")
    )
    backup_keep_days: int = field(
        default_factory=lambda: int(os.getenv("MNEMOSYNE_BACKUP_KEEP_DAYS", "14"))
    )
    backup_max_age_hours: int = field(
        default_factory=lambda: int(os.getenv("MNEMOSYNE_BACKUP_MAX_AGE_HOURS", "26"))
    )
    off_pvc_enabled: bool = field(
        default_factory=lambda: os.getenv("MNEMOSYNE_OFF_PVC_ENABLED", "false").lower()
        in {"1", "true", "yes"}
    )
    off_pvc_url: str = field(
        default_factory=lambda: os.getenv("MNEMOSYNE_OFF_PVC_URL", "")
    )
    clio_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "CLIO_SVC_URL", "http://clio.microservices.svc.cluster.local:8000"
        )
    )


settings = Settings()
