import os
from dataclasses import dataclass, field, fields


@dataclass
class Settings:
    service_port: int = field(
        default_factory=lambda: int(os.getenv("SERVICE_PORT", "8000"))
    )
    upstreams_path: str = field(
        default_factory=lambda: os.getenv("UPSTREAMS_PATH", "/app/src/upstreams.yaml")
    )

    # Cognito Auth (JWT validation)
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
    cognito_client_value: str = field(
        default_factory=lambda: os.getenv("COGNITO_CLIENT_VALUE", ""), repr=False
    )

    def __repr__(self) -> str:
        parts = []
        for item in fields(self):
            name = item.name
            if not item.repr or any(
                word in name for word in ("secret", "token", "password", "credential")
            ):
                parts.append(f"{name}=<redacted>")
            else:
                parts.append(f"{name}={getattr(self, name)!r}")
        return "Settings(" + ", ".join(parts) + ")"


settings = Settings()
