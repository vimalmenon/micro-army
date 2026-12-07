import os
from dataclasses import dataclass, field


@dataclass
class Settings:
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
    service_port: int = field(default_factory=lambda: int(os.getenv("SERVICE_PORT", "8000")))
    api_key: str = field(default_factory=lambda: os.getenv("API_KEY", ""))
    # --- Cognito Auth (Google sign-in, admin group gate) ---
    cognito_user_pool_id: str = field(default_factory=lambda: os.getenv("COGNITO_USER_POOL_ID", ""))
    cognito_app_client_id: str = field(default_factory=lambda: os.getenv("COGNITO_APP_CLIENT_ID", ""))
    cognito_region: str = field(default_factory=lambda: os.getenv("COGNITO_REGION", "us-east-1"))
    cognito_admin_group_name: str = field(default_factory=lambda: os.getenv("COGNITO_ADMIN_GROUP_NAME", "Admin"))


settings = Settings()
