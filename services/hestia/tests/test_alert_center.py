import asyncio
from unittest.mock import AsyncMock, patch

from alert_center import get_alerts, mute


def test_get_alerts_filters_watchdog_merges_state_and_sorts_by_severity():
    fake_series = [
        {
            "metric": {"alertname": "Watchdog", "alertstate": "firing", "severity": "none"},
            "value": [100, "1"],
        },
        {
            "metric": {
                "alertname": "DiskWarning",
                "alertstate": "firing",
                "severity": "warning",
                "instance": "node-1",
            },
            "value": [100, "1"],
        },
        {
            "metric": {
                "alertname": "API Down",
                "alertstate": "firing",
                "severity": "critical",
                "instance": "node-1",
            },
            "value": [100, "1"],
        },
    ]

    stored_state = {
        "prometheus:API Down": {
            "acknowledged": True,
            "muted_until": "2026-12-09T19:00:00+00:00",
            "snoozed_until": None,
        }
    }

    with (
        patch("alert_center.query", new=AsyncMock(return_value=fake_series)),
        patch("alert_center.list_states", new=AsyncMock(return_value=stored_state)),
    ):
        result = asyncio.run(get_alerts())

    assert [alert["name"] for alert in result] == ["API Down", "DiskWarning"]
    assert result[0]["severity"] == "critical"
    assert result[0]["acknowledged"] is True
    assert result[0]["muted_until"] == "2026-12-09T19:00:00+00:00"
    assert result[0]["snoozed_until"] is None
    assert result[1]["severity"] == "warning"
    assert result[1]["acknowledged"] is False
    assert result[1]["muted_until"] is None
    assert result[1]["snoozed_until"] is None


def test_mute_persists_muted_until():
    set_state = AsyncMock(return_value={})

    with patch("alert_center.set_state", new=set_state):
        asyncio.run(mute("prometheus:X", 30))

    set_state.assert_awaited_once()
    assert set_state.await_args.args == ("prometheus:X",)
    assert set_state.await_args.kwargs["muted_until"]
