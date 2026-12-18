"""Declarative upstream registry — load + validate upstreams.yaml."""

import logging
import os
from dataclasses import dataclass, field

import yaml

logger = logging.getLogger(__name__)


@dataclass
class Upstream:
    name: str
    base_url: str
    auth: str = "none"
    timeout: float = 15.0
    secret_ref: str = ""
    token: str = field(default="", repr=False)
    password: str = field(default="", repr=False)

    def __repr__(self) -> str:
        return (
            f"Upstream(name={self.name!r}, base_url={self.base_url!r}, auth={self.auth!r}, "
            f"timeout={self.timeout!r}, secret_ref={self.secret_ref!r}, credentials=<redacted>)"
        )


def load_upstreams(path: str | None = None) -> dict[str, Upstream]:
    """Load and validate the upstream registry. Raises ValueError on bad config."""
    path = path or os.getenv("UPSTREAMS_PATH", "/app/src/upstreams.yaml")
    with open(path, "r") as fh:
        data = yaml.safe_load(fh) or {}

    upstreams: dict[str, Upstream] = {}
    for raw in data.get("upstreams", []):
        name = (raw.get("name") or "").strip()
        base_url = (raw.get("base_url") or "").strip()
        if not name:
            raise ValueError("upstream entry missing 'name'")
        if not base_url:
            raise ValueError(f"upstream '{name}' missing 'base_url'")
        upstreams[name] = Upstream(
            name=name,
            base_url=base_url,
            auth=raw.get("auth", "none"),
            timeout=float(raw.get("timeout", 15)),
            secret_ref=str(raw.get("secret_ref") or ""),
            token=str(raw.get("token") or ""),
            password=str(raw.get("password") or ""),
        )
    if not upstreams:
        logger.warning("no upstreams configured in %s", path)
    return upstreams
