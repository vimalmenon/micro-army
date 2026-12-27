import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    store_backend: str = field(
        default_factory=lambda: (
            os.getenv("MNEMOSYNE_STORE_BACKEND")
            or os.getenv("MNEMOSYNE_STORE")
            or "sqlite"
        )
        .strip()
        .lower()
    )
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
        default_factory=lambda: os.getenv("CLIO_SVC_URL", "http://clio:8000")
    )
    dynamo_table: str = field(
        default_factory=lambda: os.getenv("DYNAMO_TABLE", "vimal")
    )
    aws_region: str = field(
        default_factory=lambda: os.getenv("AWS_REGION", "us-east-1")
    )
    aws_access_key_id: str = field(
        default_factory=lambda: os.getenv("AWS_ACCESS_KEY_ID", "")
    )
    aws_secret_access_key: str = field(
        default_factory=lambda: os.getenv("AWS_SECRET_ACCESS_KEY", "")
    )
    dynamo_endpoint_url: str | None = field(
        default_factory=lambda: os.getenv("DYNAMO_ENDPOINT_URL")
    )
    database_url: str = field(
        default_factory=lambda: (
            os.getenv("MNEMOSYNE_DATABASE_URL") or os.getenv("DATABASE_URL") or ""
        ).strip(),
        repr=False,
    )
    dashscope_api_key: str = field(
        default_factory=lambda: os.getenv("DASHSCOPE_API_KEY", ""),
        repr=False,
    )
    s3_bucket: str = field(
        default_factory=lambda: os.getenv("MNEMOSYNE_S3_BUCKET", "mnemosyne-images")
    )

    @property
    def dynamo_table_name(self) -> str:
        return self.dynamo_table


settings = Settings()
