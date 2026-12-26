import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    aws_access_key_id: str = field(default_factory=lambda: os.getenv("AWS_ACCESS_KEY_ID", ""))
    aws_secret_access_key: str = field(default_factory=lambda: os.getenv("AWS_SECRET_ACCESS_KEY", ""))
    aws_region: str = field(default_factory=lambda: os.getenv("AWS_REGION", "us-east-1"))
    dynamo_endpoint_url: str | None = field(default_factory=lambda: os.getenv("DYNAMO_ENDPOINT_URL") or None)
    dynamo_table_name: str = field(default_factory=lambda: os.getenv("DYNAMO_TABLE", "vimal"))
    service_port: int = field(default_factory=lambda: int(os.getenv("SERVICE_PORT", "8000")))
    
    # Storage backend selection: "dynamo" or "postgres"
    storage_backend: str = field(default_factory=lambda: os.getenv("STORAGE_BACKEND", "dynamo"))
    
    # PostgreSQL settings
    pg_host: str = field(default_factory=lambda: os.getenv("PG_HOST", "localhost"))
    pg_port: int = field(default_factory=lambda: int(os.getenv("PG_PORT", "5432")))
    pg_dbname: str = field(default_factory=lambda: os.getenv("PG_DBNAME", "clio"))
    pg_user: str = field(default_factory=lambda: os.getenv("PG_USER", "clio"))
    pg_password: str = field(default_factory=lambda: os.getenv("PG_PASSWORD", ""))
    pg_table_name: str = field(default_factory=lambda: os.getenv("PG_TABLE_NAME", "kv_store"))


settings = Settings()
