import asyncio
from unittest.mock import AsyncMock, patch

from telemetry import get_telemetry, record_event


def _run(coro):
    return asyncio.run(coro)


def test_record_event_increments_count():
    with patch(
        "telemetry.get_item",
        new=AsyncMock(side_effect=[None, {"counts": {"session_start": "1"}}]),
    ), patch("telemetry.put_item", new=AsyncMock(return_value={})) as put_item:
        _run(record_event("session_start"))
        result = _run(record_event("session_start"))

    assert result["count"] == 2
    assert put_item.await_args.args[:2] == ("telemetry", "counts")
    assert put_item.await_args.kwargs["counts"] == {"session_start": 2}


def test_get_telemetry_empty():
    with patch("telemetry.get_item", new=AsyncMock(return_value=None)):
        result = _run(get_telemetry())

    assert result == {"counts": {}, "last_event_at": None, "total": 0}


def test_record_event_empty_event():
    with patch("telemetry.get_item", new=AsyncMock()) as get_item, patch(
        "telemetry.put_item", new=AsyncMock()
    ) as put_item:
        assert _run(record_event("  "))["count"] == 0

    get_item.assert_not_awaited()
    put_item.assert_not_awaited()
