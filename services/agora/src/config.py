import os

from pydantic import BaseModel, ConfigDict, Field


def _env(name: str, default: str) -> str:
    return os.getenv(name, default)


class Settings(BaseModel):
    """Agora service settings loaded from environment variables."""

    model_config = ConfigDict(extra="forbid")

    service_port: int = Field(default_factory=lambda: int(_env("SERVICE_PORT", "8000")))
    upstreams_path: str = Field(
        default_factory=lambda: _env("UPSTREAMS_PATH", "/app/src/upstreams.yaml")
    )
    clio_svc_url: str = Field(
        default_factory=lambda: _env(
            "CLIO_SVC_URL", "http://clio.microservices.svc.cluster.local:8000"
        )
    )
    grafana_svc_url: str = Field(
        default_factory=lambda: _env(
            "GRAFANA_SVC_URL", "http://prometheus-grafana.monitoring.svc.cluster.local"
        )
    )
    github_svc_url: str = Field(
        default_factory=lambda: _env("GITHUB_SVC_URL", "https://api.github.com")
    )

    # Cognito Auth (JWT validation)
    cognito_user_pool_id: str = Field(
        default_factory=lambda: _env("COGNITO_USER_POOL_ID", "")
    )
    cognito_app_client_id: str = Field(
        default_factory=lambda: _env("COGNITO_APP_CLIENT_ID", "")
    )
    cognito_region: str = Field(
        default_factory=lambda: _env("COGNITO_REGION", "us-east-1")
    )
    cognito_admin_group_name: str = Field(
        default_factory=lambda: _env("COGNITO_ADMIN_GROUP_NAME", "Admin")
    )
    cognito_client_value: str = Field(
        default_factory=lambda: _env("COGNITO_CLIENT_VALUE", ""), repr=False
    )

    def __repr__(self) -> str:
        parts = []
        for name, info in type(self).model_fields.items():
            if not info.repr or any(
                word in name for word in ("secret", "token", "password", "credential")
            ):
                parts.append(f"{name}=<redacted>")
            else:
                parts.append(f"{name}={getattr(self, name)!r}")
        return "Settings(" + ", ".join(parts) + ")"


settings = Settings()
