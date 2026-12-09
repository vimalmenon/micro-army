"""Unified alert feed backed by Prometheus and persisted alert state."""

import logging
from datetime import datetime, timedelta, timezone

from alert_store import list_states, set_state
from prometheus_api import query

logger = logging.getLogger(__name__)

_SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


async def get_alerts() -> list[dict]:
    """Return firing Prometheus alerts merged with persisted state."""
    try:
        series = await query('ALERTS{alertstate="firing"}')
        states = await list_states()

        alerts = []
        for item in series:
            metric = item.get("metric", {})
            alertname = metric.get("alertname")
            if not alertname or alertname == "Watchdog":
                continue

            severity = metric.get("severity", "info")
            if severity not in _SEVERITY_ORDER:
                severity = "info"

            alert_id = f"prometheus:{alertname}"
            state = states.get(alert_id, {})

            alerts.append(
                {
                    "id": alert_id,
                    "source": "prometheus",
                    "name": alertname,
                    "severity": severity,
                    "labels": metric,
                    "acknowledged": state.get("acknowledged", False),
                    "muted_until": state.get("muted_until"),
                    "snoozed_until": state.get("snoozed_until"),
                }
            )

        alerts.sort(key=lambda alert: (_SEVERITY_ORDER[alert["severity"]], alert["name"]))
        return alerts
    except Exception:  # noqa: BLE001 — alerts must not break the admin UI
        logger.exception("failed to load alerts")
        return []


async def acknowledge(alert_id: str) -> dict:
    """Acknowledge an alert."""
    return await set_state(alert_id, acknowledged=True)


async def mute(alert_id: str, minutes: int) -> dict:
    """Mute an alert for the requested number of minutes."""
    muted_until = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    return await set_state(alert_id, muted_until=muted_until.isoformat())


async def snooze(alert_id: str, minutes: int) -> dict:
    """Snooze an alert for the requested number of minutes."""
    snoozed_until = datetime.now(timezone.utc) + timedelta(minutes=minutes)
    return await set_state(alert_id, snoozed_until=snoozed_until.isoformat())
