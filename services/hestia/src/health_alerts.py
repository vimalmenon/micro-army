"""Detect service health transitions and notify subscribed browsers."""

from datetime import datetime, timezone
import logging

from clio_client import get_item, put_item
from push import send_notification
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
