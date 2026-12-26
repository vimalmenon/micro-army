import os
from dataclasses import dataclass, field


def _default_store_backend() -> str:
    for key in (
        "CLIO_BACKEND",
        "CLIO_STORE_BACKEND",
        "STORE_BACKEND",
        "KV_BACKEND",
    ):
        value = (os.getenv(key) or "").strip()
        if value:
            return value.lower()
    return "dynamo"


def _default_database_url() -> str:
    for key in (
        "CLIO_DATABASE_URL",
        "DATABASE_URL",
        "CLIO_POSTGRES_URL",
        "POSTGRES_URL",
    ):
        value = (os.getenv(key) or "").strip()
        if value:
            return value
    return ""


def _default_dual_write() -> bool:
    """Return True if dual-write mode is enabled (COM-28)."""
    for key in ("CLIO_DUAL_WRITE", "DUAL_WRITE"):
        value = (os.getenv(key) or "").strip().lower()
        if value in ("1", "true", "yes", "on"):
            return True
    return False


@dataclass
class Settings:
    aws_access_key_id: str = field(default_factory=lambda: os.getenv("AWS_ACCESS_KEY_ID", ""))
    aws_secret_access_key: str = field(default_factory=lambda: os.getenv("AWS_SECRET_ACCESS_KEY", ""))
    aws_region: str = field(default_factory=lambda: os.getenv("AWS_REGION", "us-east-1"))
    dynamo_endpoint_url: str | None = field(default_factory=lambda: os.getenv("DYNAMO_ENDPOINT_URL") or None)
    dynamo_table_name: str = field(default_factory=lambda: os.getenv("DYNAMO_TABLE", "vimal"))
    store_backend: str = field(default_factory=_default_store_backend)
    database_url: str = field(default_factory=_default_database_url)
    pg_table_name: str = field(default_factory=lambda: os.getenv("CLIO_PG_TABLE", "vimal"))
    dual_write: bool = field(default_factory=_default_dual_write)
    service_port: int = field(default_factory=lambda: int(os.getenv("SERVICE_PORT", "8000")))

    @property
    def backend(self) -> str:
        """Alias for the selected KV backend (dynamo or postgres)."""
        return self.store_backend

    @property
    def postgres_url(self) -> str:
        """Alias for the PostgreSQL connection URL."""
        return self.database_url


settings = Settings()
