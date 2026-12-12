"""Editable, versioned scope for the Business Oracle."""

import logging
from datetime import datetime, timezone

from athena_client import UpstreamError  # noqa: F401
from clio_client import get_item, put_item

logger = logging.getLogger(__name__)

SCOPE_APP = "oracle-scope"
SCOPE_ID = "current"

DEFAULT_SCOPE_TEXT = (
    "The Business Oracle covers the Complete Automate platform — the admin "
    "console (admin.completeautomate.com), all internal microservices "
    "(hestia, clio, athena, pythia, sophia, helios, iris, orpheus, angelos, "
    "argus, atlas, hermes), the Kubernetes (Olympus k3s) cluster, and platform "
    "maturity & best practices. Out of scope: unrelated personal matters, "
    "finance, HR, and general topics unrelated to the platform."
)

DEFAULT_IN_SCOPE = [
    "admin console",
    "microservices",
    "Kubernetes (Olympus k3s) cluster",
    "platform maturity & best practices",
]

DEFAULT_OUT_OF_SCOPE = [
    "personal matters",
    "finance",
    "HR/hiring",
    "topics unrelated to the platform",
]


def _now() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _default() -> dict:
    """Return the default Oracle scope document."""
    return {
        "scope_text": DEFAULT_SCOPE_TEXT,
        "in_scope": list(DEFAULT_IN_SCOPE),
        "out_of_scope": list(DEFAULT_OUT_OF_SCOPE),
        "version": 0,
        "updated_at": None,
        "updated_by": "system-default",
        "history": [],
    }


def _coerce(item: dict | None) -> dict:
    """Normalize a stored scope document."""
    scope = _default()
    if not isinstance(item, dict):
        return scope

    if isinstance(item.get("scope_text"), str) and item["scope_text"].strip():
        scope["scope_text"] = item["scope_text"]

    for key in ("in_scope", "out_of_scope"):
        value = item.get(key)
        if isinstance(value, list):
            scope[key] = [entry for entry in value if isinstance(entry, str)]

    version = item.get("version")
    if isinstance(version, bool):
        version = None
    elif isinstance(version, str):
        try:
            version = int(version)
        except ValueError:
            version = None
    if isinstance(version, int) and version >= 0:
        scope["version"] = version

    if isinstance(item.get("updated_at"), str) or item.get("updated_at") is None:
        scope["updated_at"] = item.get("updated_at")

    if isinstance(item.get("updated_by"), str):
        scope["updated_by"] = item["updated_by"]

    if isinstance(item.get("history"), list):
        scope["history"] = list(item["history"])

    return scope


async def get_scope() -> dict:
    """Load and normalize the current Oracle scope."""
    item = await get_item(SCOPE_APP, SCOPE_ID)
    return _coerce(item)


async def get_scope_text() -> str:
    """Return the current Oracle scope text."""
    return (await get_scope())["scope_text"]


async def set_scope(
    scope_text: str,
    in_scope: list[str] | None = None,
    out_of_scope: list[str] | None = None,
    updated_by: str = "admin",
) -> dict:
    """Persist a new Oracle scope version."""
    if not isinstance(scope_text, str) or not scope_text.strip():
        raise ValueError("scope_text is required")

    current = await get_scope()
    new_version = current["version"] + 1
    history = list(current["history"])
    history.append(
        {
            "scope_text": current["scope_text"],
            "version": current["version"],
            "updated_by": current["updated_by"],
            "updated_at": current["updated_at"],
        }
    )

    persisted = await put_item(
        SCOPE_APP,
        SCOPE_ID,
        scope_text=scope_text,
        in_scope=current["in_scope"] if in_scope is None else in_scope,
        out_of_scope=(
            current["out_of_scope"] if out_of_scope is None else out_of_scope
        ),
        version=new_version,
        updated_by=updated_by,
        updated_at=_now(),
        history=history[-20:],
    )
    return _coerce(persisted)
