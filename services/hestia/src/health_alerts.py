"""Detect service health transitions and notify subscribed browsers."""

import logging
from datetime import datetime, timezone

from clio_client import get_item, put_item
from config import settings
from push import send_notification
from self_health import check_root_disk_usage, get_self_health
from service_health import check_all_services

APP_PARTITION = "health-alerts"
STATE_ID = "last-degraded"
ADMIN_URL = "https://admin.completeautomate.com/architecture"

logger = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _load_degraded() -> set[str]:
    item = await get_item(APP_PARTITION, STATE_ID)
    if item is None:
        return set()
    return set(item.get("degraded") or [])


async def _save_degraded(degraded: set[str]) -> None:
    await put_item(
        APP_PARTITION,
        STATE_ID,
        degraded=sorted(degraded),
        updated_at=_now(),
    )


async def _push(title: str, body: str) -> bool:
    try:
        await send_notification(title, body, ADMIN_URL)
        return True
    except Exception:
        logger.warning("Health alert push failed", exc_info=True)
        return False


async def check_and_notify() -> dict:
    services = await check_all_services()
    current = {service.name for service in services if service.status != "up"}
    previous = await _load_degraded()
    new_degraded = current - previous
    recovered = previous - current
    pushed = 0

    services_by_name = {service.name: service for service in services}
    for name in sorted(new_degraded):
        service = services_by_name.get(name)
        status = service.status if service is not None else "down"
        if await _push(
            f"⚠️ {name} is {status}",
            f"Service {name} stopped responding ({status}). Check the admin dashboard.",
        ):
            pushed += 1

    for name in sorted(recovered):
        if await _push(f"✅ {name} recovered", f"Service {name} is back up."):
            pushed += 1

    if new_degraded or recovered:
        try:
            await _save_degraded(current)
        except Exception:
            logger.warning("Failed to persist health alert state", exc_info=True)

    return {
        "degraded": sorted(current),
        "new_degraded": sorted(new_degraded),
        "recovered": sorted(recovered),
        "pushed": pushed,
        "checked_at": _now(),
    }


async def check_self_health_and_notify() -> dict:
    """Check hestia's own self-health metrics and notify on degradation (COM-246).

    Gated by settings.self_monitor_enabled (COM-247 feature flag). Tracks
    warning/critical self-health metrics in Clio (separate state item) and pushes
    a notification on each new degradation (and, optionally, recovery). Never
    raises — monitoring must not crash the app.
    """
    try:
        if not settings.self_monitor_enabled:
            return {"enabled": False, "checked_at": _now()}

        health = await get_self_health()
        current_states: dict[str, str] = {
            m["key"]: m["status"]
            for m in health.get("metrics", [])
            if m.get("status") in ("warning", "critical")
        }

        item = await get_item(APP_PARTITION, settings.self_monitor_state_id)
        previous: dict[str, str] = dict(item.get("states") or {}) if item else {}

        new = {
            key for key, status in current_states.items() if previous.get(key) != status
        }
        recovered = set(previous) - set(current_states)
        pushed = 0

        for key in sorted(new):
            if await _push(
                f"⚠️ Hestia self-health: {key} is {current_states[key]}",
                f"Admin dashboard self-metric '{key}' is {current_states[key]}. "
                "Check /api/v1/self-health.",
            ):
                pushed += 1

        if settings.self_monitor_notify_recovered:
            for key in sorted(recovered):
                if await _push(
                    f"✅ Hestia self-health: {key} recovered",
                    f"Admin dashboard self-metric '{key}' has recovered. "
                    "Check /api/v1/self-health.",
                ):
                    pushed += 1

        if current_states != previous:
            await put_item(
                APP_PARTITION,
                settings.self_monitor_state_id,
                states=current_states,
                updated_at=_now(),
            )

        return {
            "enabled": True,
            "status": health.get("status"),
            "degraded_metrics": sorted(current_states),
            "new": sorted(new),
            "recovered": sorted(recovered),
            "pushed": pushed,
            "checked_at": _now(),
        }
    except Exception as exc:
        logger.warning("Self-health alert check failed: %s", exc, exc_info=True)
        return {"enabled": True, "error": str(exc), "checked_at": _now()}


async def check_root_disk_and_notify() -> dict:
    """Emit a health alert through the existing push path when root disk >= 80%."""
    try:
        result = check_root_disk_usage()
        usage = result.get("usage", 0.0)
        if not result.get("alert"):
            response = {
                "alert": False,
                "usage": usage,
                "pushed": 0,
                "checked_at": _now(),
            }
            if "error" in result:
                response["error"] = result["error"]
            return response
        pushed_ok = await _push(
            f"⚠️ Hestia root disk usage is {usage:.1f}%",
            f"Root disk usage is {usage:.1f}% (threshold "
            f"{result.get('threshold_percent', 80.0)}%). Free space on the Hestia host.",
        )
        if not pushed_ok:
            logger.error("Root disk usage alert push failed for %.1f%% usage", usage)
            return {
                "alert": False,
                "usage": usage,
                "pushed": 0,
                "error": "Failed to push root disk alert",
                "checked_at": _now(),
            }
        return {"alert": True, "usage": usage, "pushed": 1, "checked_at": _now()}
    except Exception as exc:
        logger.error("Root disk usage alert check failed: %s", exc, exc_info=True)
        return {
            "alert": False,
            "usage": None,
            "pushed": 0,
            "error": str(exc),
            "checked_at": _now(),
        }


check_root_disk_usage_and_notify = check_root_disk_and_notify
check_disk_usage_and_notify = check_root_disk_and_notify
emit_root_disk_usage_alert = check_root_disk_and_notify
notify_root_disk_usage = check_root_disk_and_notify
