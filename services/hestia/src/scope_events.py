"""Scope-change event hooks and downstream context propagation (COM-822).

When a scope or scope profile is updated, ``emit_scope_change`` records an
event in the ``scope-change-events`` Clio app and invokes registered downstream
hooks. The default hooks refresh the cached scope context used by chatbot
intent routing, analytics and automations so they stop serving stale scope data
after a scope change completes.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from clio_client import put_item, query_items

logger = logging.getLogger(__name__)

SCOPE_EVENTS_APP = "scope-change-events"
EVENT_TYPE = "scope.changed"
TARGET_INTENT_ROUTING = "intent_routing"
TARGET_ANALYTICS = "analytics"
TARGET_AUTOMATIONS = "automations"
DEFAULT_TARGETS = (TARGET_INTENT_ROUTING, TARGET_ANALYTICS, TARGET_AUTOMATIONS)

Listener = Callable[[dict], Awaitable[dict | None]]

_LISTENERS: dict[str, Listener] = {}
_DEFAULTS_LOADED = False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _scope_snapshot(scope: object) -> dict:
    source = scope if isinstance(scope, dict) else {}
    return {
        "scope_text": str(source.get("scope_text") or ""),
        "in_scope": [str(item) for item in (source.get("in_scope") or [])],
        "out_of_scope": [str(item) for item in (source.get("out_of_scope") or [])],
    }


def _ensure_default_listeners() -> None:
    """Register built-in downstream refresh hooks once."""
    global _DEFAULTS_LOADED
    if _DEFAULTS_LOADED:
        return
    import automation_context
    import intent_router
    import metrics_dashboard

    _LISTENERS.setdefault(TARGET_INTENT_ROUTING, intent_router.refresh_scope_context)
    _LISTENERS.setdefault(TARGET_ANALYTICS, metrics_dashboard.refresh_scope_context)
    _LISTENERS.setdefault(TARGET_AUTOMATIONS, automation_context.refresh_scope_context)
    _DEFAULTS_LOADED = True


def register_scope_change_listener(name: str, listener: Listener) -> None:
    """Register (or replace) a downstream hook for scope-change events."""
    key = (name or "").strip()
    if not key:
        raise ValueError("listener name is required")
    if not callable(listener):
        raise ValueError("listener must be callable")
    _LISTENERS[key] = listener


def unregister_scope_change_listener(name: str) -> None:
    """Remove a registered listener by name (no-op when absent)."""
    _LISTENERS.pop((name or "").strip(), None)


def list_scope_change_listeners() -> list[str]:
    """Return the sorted names of listeners that will receive events."""
    _ensure_default_listeners()
    return sorted(_LISTENERS)


def clear_custom_listeners() -> None:
    """Remove listeners other than the built-in default targets (tests)."""
    _ensure_default_listeners()
    for name in list(_LISTENERS):
        if name not in DEFAULT_TARGETS:
            _LISTENERS.pop(name, None)


async def _dispatch(event: dict) -> dict[str, dict]:
    """Invoke every registered listener and collect per-target results."""
    _ensure_default_listeners()
    results: dict[str, dict] = {}
    for target in sorted(_LISTENERS):
        listener = _LISTENERS[target]
        try:
            outcome = await listener(event)
            details = outcome if isinstance(outcome, dict) else {}
            results[target] = {
                **details,
                "target": target,
                "status": str(details.get("status") or "refreshed"),
            }
        except Exception as exc:  # noqa: BLE001 — one listener must not block others
            logger.warning("scope event listener %s failed: %s", target, exc)
            results[target] = {
                "target": target,
                "status": "failed",
                "error": str(exc),
            }
    return results


async def _persist_event(event: dict) -> dict:
    fields = {
        key: value for key, value in event.items() if key not in {"id", "event_type"}
    }
    return await put_item(
        SCOPE_EVENTS_APP,
        event["id"],
        event_type=event.get("event_type", EVENT_TYPE),
        **fields,
    )


async def emit_scope_change(
    *,
    profile: str | None = None,
    scope_kind: str = "scope",
    from_version: int = 0,
    to_version: int = 0,
    action: str = "update",
    actor: str = "admin",
    reason: str = "",
    changed_fields: list[str] | None = None,
    scope_snapshot: dict | None = None,
    event_id: str | None = None,
    persist: bool = True,
) -> dict:
    """Emit a scope-change event and propagate it to all downstream hooks.

    Downstream failures are captured in ``propagation`` and never raise; event
    persistence is best-effort with a short timeout so scope updates complete
    even when Clio is unavailable. Returns the emitted event document.
    """
    now = _now()
    event = {
        "id": event_id or f"scope-event-{uuid.uuid4().hex[:12]}",
        "event_type": EVENT_TYPE,
        "scope_kind": (scope_kind or "scope").strip() or "scope",
        "profile": (profile or "").strip().casefold(),
        "from_version": int(from_version or 0),
        "version": int(to_version or 0),
        "action": (action or "update").strip() or "update",
        "actor": (actor or "admin").strip() or "admin",
        "reason": reason or "",
        "changed_fields": list(changed_fields or []),
        "changed_at": now,
        "emitted_at": now,
        "scope": _scope_snapshot(scope_snapshot),
        "targets": list_scope_change_listeners(),
        "propagation": {},
        "persisted": False,
    }
    event["propagation"] = await _dispatch(event)
    if persist:
        try:
            await asyncio.wait_for(_persist_event(event), timeout=3.0)
            event["persisted"] = True
        except Exception as exc:  # noqa: BLE001 — event emission is fail-soft
            logger.warning("scope event persistence failed: %s", exc)
    logger.info(
        "scope change event emitted: %s (%s/%s v%s -> v%s by %s; targets=%s)",
        event["id"],
        event["scope_kind"],
        event["profile"] or "global",
        event["from_version"],
        event["version"],
        event["actor"],
        {
            target: result.get("status")
            for target, result in event["propagation"].items()
        },
    )
    return event


async def propagate_event(event: dict) -> dict:
    """Re-run downstream propagation for an already-built event."""
    copied = dict(event)
    copied["propagation"] = await _dispatch(copied)
    return copied


async def list_scope_change_events(
    limit: int = 50, profile: str | None = None
) -> list[dict]:
    """Return recent scope-change events, newest first (fail-soft on query errors)."""
    items = await query_items(SCOPE_EVENTS_APP)
    events = [
        {
            **{key: value for key, value in item.items() if key not in {"app", "id"}},
            "id": item.get("id"),
        }
        for item in items
        if isinstance(item, dict)
    ]
    wanted = (profile or "").strip().casefold()
    if wanted:
        events = [
            event
            for event in events
            if str(event.get("profile") or "").strip().casefold() == wanted
        ]
    events.sort(key=lambda event: str(event.get("changed_at") or ""), reverse=True)
    return events[: max(1, int(limit or 50))]
