"""Cached scope context for downstream automation jobs (COM-822)."""

from datetime import datetime, timezone

_SCOPE_CONTEXT: dict | None = None
_SCOPE_GENERATION = 0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def refresh_scope_context(event: dict) -> dict:
    """Refresh the automation context from a scope-change event."""
    global _SCOPE_CONTEXT, _SCOPE_GENERATION
    scope = event.get("scope") if isinstance(event.get("scope"), dict) else {}
    _SCOPE_GENERATION += 1
    _SCOPE_CONTEXT = {
        "target": "automations",
        "status": "refreshed",
        "event_id": str(event.get("id") or ""),
        "profile": str(event.get("profile") or ""),
        "scope_version": int(event.get("version") or 0),
        "action": str(event.get("action") or ""),
        "scope_text": str(scope.get("scope_text") or ""),
        "in_scope": [str(item) for item in (scope.get("in_scope") or [])],
        "out_of_scope": [str(item) for item in (scope.get("out_of_scope") or [])],
        "refreshed_at": _now(),
        "generation": _SCOPE_GENERATION,
    }
    return dict(_SCOPE_CONTEXT)


def get_scope_context() -> dict | None:
    """Return the automation scope context last refreshed by an event."""
    return dict(_SCOPE_CONTEXT) if _SCOPE_CONTEXT is not None else None


def get_scope_generation() -> int:
    return _SCOPE_GENERATION


def clear_scope_context() -> None:
    global _SCOPE_CONTEXT, _SCOPE_GENERATION
    _SCOPE_CONTEXT = None
    _SCOPE_GENERATION = 0
