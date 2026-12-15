"""Editable, versioned scope for the Business Oracle."""

import difflib
import logging
from datetime import datetime, timezone

import scope_audit
from athena_client import UpstreamError  # noqa: F401
from clio_client import get_item, put_item
from scope_validation import validate_scope_change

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
        history = []
        for entry in item["history"]:
            if not isinstance(entry, dict):
                continue

            entry_version = entry.get("version")
            if isinstance(entry_version, str):
                try:
                    entry_version = int(entry_version)
                except ValueError:
                    pass

            history.append(
                {
                    "version": entry_version,
                    "scope_text": entry.get("scope_text", ""),
                    "in_scope": (
                        [
                            value
                            for value in entry.get("in_scope", [])
                            if isinstance(value, str)
                        ]
                        if isinstance(entry.get("in_scope"), list)
                        else []
                    ),
                    "out_of_scope": (
                        [
                            value
                            for value in entry.get("out_of_scope", [])
                            if isinstance(value, str)
                        ]
                        if isinstance(entry.get("out_of_scope"), list)
                        else []
                    ),
                    "updated_by": entry.get("updated_by", ""),
                    "updated_at": entry.get("updated_at"),
                }
            )
        scope["history"] = history

    return scope


async def get_scope() -> dict:
    """Load and normalize the current Oracle scope."""
    item = await get_item(SCOPE_APP, SCOPE_ID)
    return _coerce(item)


async def get_scope_text() -> str:
    """Return the current Oracle scope text."""
    return (await get_scope())["scope_text"]


class ScopeVersionConflict(ValueError):
    """Raised when an optimistically-concurrent scope update targets a stale version."""

    def __init__(self, expected: int, actual: int):
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"scope version conflict: expected {expected}, current is {actual}"
        )


async def set_scope(
    scope_text: str,
    in_scope: list[str] | None = None,
    out_of_scope: list[str] | None = None,
    updated_by: str = "admin",
    expected_version: int | None = None,
    reason: str = "",
    validate: bool = True,
    action: str = "update",
) -> dict:
    """Persist a new Oracle scope version (validated against the Linear backlog)."""
    if not isinstance(scope_text, str) or not scope_text.strip():
        raise ValueError("scope_text is required")

    current = await get_scope()
    if expected_version is not None and int(expected_version) != int(
        current["version"]
    ):
        raise ScopeVersionConflict(int(expected_version), int(current["version"]))

    proposed_in = current["in_scope"] if in_scope is None else in_scope
    proposed_out = current["out_of_scope"] if out_of_scope is None else out_of_scope
    validation = (
        await validate_scope_change(current["in_scope"], proposed_in, proposed_out)
        if validate
        else {"conflicts": [], "warnings": [], "archived_story_ids": []}
    )

    new_version = current["version"] + 1
    history = list(current["history"])
    history.append(
        {
            "version": current["version"],
            "scope_text": current["scope_text"],
            "in_scope": list(current["in_scope"]),
            "out_of_scope": list(current["out_of_scope"]),
            "updated_by": current["updated_by"],
            "updated_at": current["updated_at"],
        }
    )

    persisted = await put_item(
        SCOPE_APP,
        SCOPE_ID,
        scope_text=scope_text,
        in_scope=proposed_in,
        out_of_scope=proposed_out,
        version=new_version,
        updated_by=updated_by,
        updated_at=_now(),
        history=history[-20:],
    )
    result = _coerce(persisted)
    result["warnings"] = validation["warnings"]
    result["archived_story_ids"] = validation["archived_story_ids"]
    try:
        await scope_audit.record_scope_change(
            actor=updated_by,
            reason=reason,
            from_version=current["version"],
            to_version=new_version,
            old_scope_text=current["scope_text"],
            new_scope_text=scope_text,
            old_in_scope=current["in_scope"],
            new_in_scope=proposed_in,
            old_out_of_scope=current["out_of_scope"],
            new_out_of_scope=proposed_out,
            action=action,
        )
    except Exception as exc:  # audit is best-effort; the scope change already persisted
        logger.error("scope change audit write failed: %s", exc)
    return result


async def patch_scope(
    scope_text: str | None = None,
    in_scope: list[str] | None = None,
    out_of_scope: list[str] | None = None,
    expected_version: int | None = None,
    updated_by: str = "admin",
    reason: str = "",
) -> dict:
    """Partial update — merges provided fields over current then creates a new version via set_scope."""
    if scope_text is None and in_scope is None and out_of_scope is None:
        raise ValueError("no fields to update")

    current = await get_scope()
    new_text = current["scope_text"] if scope_text is None else scope_text
    new_in = current["in_scope"] if in_scope is None else in_scope
    new_out = current["out_of_scope"] if out_of_scope is None else out_of_scope

    return await set_scope(
        new_text,
        new_in,
        new_out,
        updated_by=updated_by,
        expected_version=expected_version,
        reason=reason,
    )


async def list_versions() -> list[dict]:
    """Return all available Oracle scope versions in ascending order."""
    current = await get_scope()
    versions = {}

    for entry in current["history"]:
        version = entry.get("version")
        if not isinstance(version, int) or isinstance(version, bool):
            continue
        versions[version] = {
            "version": version,
            "scope_text": entry.get("scope_text", ""),
            "in_scope": list(entry.get("in_scope", [])),
            "out_of_scope": list(entry.get("out_of_scope", [])),
            "updated_by": entry.get("updated_by", ""),
            "updated_at": entry.get("updated_at"),
            "is_current": False,
        }

    current_version = current["version"]
    versions[current_version] = {
        "version": current_version,
        "scope_text": current["scope_text"],
        "in_scope": list(current["in_scope"]),
        "out_of_scope": list(current["out_of_scope"]),
        "updated_by": current["updated_by"],
        "updated_at": current["updated_at"],
        "is_current": True,
    }

    return [versions[version] for version in sorted(versions)]


async def get_version(version: int) -> dict | None:
    """Return a single Oracle scope version."""
    for snapshot in await list_versions():
        if snapshot["version"] == version:
            return snapshot
    return None


async def diff_versions(a: int, b: int) -> dict | None:
    """Return the differences between two Oracle scope versions."""
    from_version = await get_version(a)
    to_version = await get_version(b)
    if from_version is None or to_version is None:
        return None

    from_text = from_version["scope_text"]
    to_text = to_version["scope_text"]
    diff = difflib.unified_diff(
        from_text.splitlines(),
        to_text.splitlines(),
        fromfile=f"v{a}",
        tofile=f"v{b}",
        lineterm="",
    )

    return {
        "from": a,
        "to": b,
        "scope_text": {
            "changed": from_text != to_text,
            "unified": "\n".join(diff),
        },
        "in_scope": {
            "added": [
                item
                for item in to_version["in_scope"]
                if item not in from_version["in_scope"]
            ],
            "removed": [
                item
                for item in from_version["in_scope"]
                if item not in to_version["in_scope"]
            ],
        },
        "out_of_scope": {
            "added": [
                item
                for item in to_version["out_of_scope"]
                if item not in from_version["out_of_scope"]
            ],
            "removed": [
                item
                for item in from_version["out_of_scope"]
                if item not in to_version["out_of_scope"]
            ],
        },
    }


async def rollback_scope(
    version: int, updated_by: str = "admin", reason: str = ""
) -> dict:
    """Create a new Oracle scope version from an existing version."""
    target = await get_version(version)
    if target is None:
        raise ValueError(f"version {version} not found")

    return await set_scope(
        target["scope_text"],
        target["in_scope"],
        target["out_of_scope"],
        updated_by=updated_by,
        reason=reason,
        action="rollback",
    )
