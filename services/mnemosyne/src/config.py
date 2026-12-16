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


settings = Settings()
