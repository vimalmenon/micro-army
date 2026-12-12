"""Client for forwarding frontend activity events to Loki."""

import json
import logging
import time

import httpx
from shared.correlation import correlation_headers

from config import settings
from event_schema import UserActivityEvent

APP_LABEL = "helios"
logger = logging.getLogger(__name__)


async def push_events(events: list[UserActivityEvent]) -> bool:
    """Push frontend activity events to Loki, failing soft on upstream errors."""
    grouped: dict[str, list[list[str]]] = {}

    for event in events:
        timestamp = (
            int(event.timestamp.timestamp() * 1_000_000_000)
            if event.timestamp is not None
            else int(time.time() * 1_000_000_000)
        )
        event_type = event.type.value
        grouped.setdefault(event_type, []).append(
            [
                str(timestamp),
                json.dumps(event.model_dump(mode="json", exclude_none=True)),
            ]
        )

    payload = {
        "streams": [
            {
                "stream": {"app": APP_LABEL, "type": event_type},
                "values": values,
            }
            for event_type, values in grouped.items()
        ]
    }
    url = f"{settings.loki_svc_url.rstrip('/')}/loki/api/v1/push"

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                url,
                json=payload,
                headers=correlation_headers(),
            )

        if response.status_code not in (200, 204):
            logger.warning(
                "loki event push returned %s: %s",
                response.status_code,
                response.text[:300],
            )
            return False

        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("failed to push events to Loki: %s", exc)
        return False
