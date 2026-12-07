import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    dynamo_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "DYNAMO_SVC_URL", "http://clio.microservices.svc.cluster.local:8000"
        )
    )
    s3_svc_url: str = field(
        default_factory=lambda: os.getenv(
            "S3_SVC_URL", "http://atlas.microservices.svc.cluster.local:8000"
        )
    )
    service_port: int = field(default_factory=lambda: int(os.getenv("SERVICE_PORT", "8000")))
    max_file_size: int = field(default_factory=lambda: int(os.getenv("MAX_FILE_SIZE", "10_485_760")))  # 10MB
    allowed_extensions: list[str] = field(
        default_factory=lambda: os.getenv("ALLOWED_EXTENSIONS", "png,jpg,jpeg,gif,pdf,txt,md,svg,csv,json").split(",")
    )
    # --- Cognito Auth (Google sign-in) ---
    cognito_user_pool_id: str = field(default_factory=lambda: os.getenv("COGNITO_USER_POOL_ID", ""))
    cognito_app_client_id: str = field(default_factory=lambda: os.getenv("COGNITO_APP_CLIENT_ID", ""))
    cognito_region: str = field(default_factory=lambda: os.getenv("COGNITO_REGION", "us-east-1"))
    cognito_hosted_ui_domain: str = field(default_factory=lambda: os.getenv("COGNITO_HOSTED_UI_DOMAIN", ""))
    cognito_admin_group_name: str = field(default_factory=lambda: os.getenv("COGNITO_ADMIN_GROUP_NAME", "admin"))


settings = Settings()
