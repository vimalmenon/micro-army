import asyncio
import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from event_schema import EventType, UserActivityEvent
from events_client import push_events


def _event(event_type: EventType, timestamp: datetime | None = None):
    return UserActivityEvent(type=event_type, page="/home", timestamp=timestamp)


def test_push_events_posts_to_loki_push():
    response = MagicMock(status_code=204)
    events = [_event(EventType.PAGE_VIEW), _event(EventType.INTERACTION)]

    with patch("events_client.httpx.AsyncClient") as mock_http:
        mock_http.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=response
        )
        assert asyncio.run(push_events(events))
        post_call = mock_http.return_value.__aenter__.return_value.post.call_args

    assert post_call.args[0].endswith("/loki/api/v1/push")
    for stream in post_call.kwargs["json"]["streams"]:
        assert stream["stream"]["app"] == "helios"
        assert stream["stream"]["type"]


def test_push_events_groups_by_type():
    response = MagicMock(status_code=204)
    same_type = [_event(EventType.PAGE_VIEW), _event(EventType.PAGE_VIEW)]
    different_types = [_event(EventType.PAGE_VIEW), _event(EventType.ERROR)]

    with patch("events_client.httpx.AsyncClient") as mock_http:
        post = AsyncMock(return_value=response)
        mock_http.return_value.__aenter__.return_value.post = post

        asyncio.run(push_events(same_type))
        same_payload = post.call_args.kwargs["json"]

        asyncio.run(push_events(different_types))
        different_payload = post.call_args.kwargs["json"]

    assert len(same_payload["streams"]) == 1
    assert len(different_payload["streams"]) == 2


def test_push_events_returns_true_on_204():
    response = MagicMock(status_code=204)

    with patch("events_client.httpx.AsyncClient") as mock_http:
        mock_http.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=response
        )
        assert asyncio.run(push_events([_event(EventType.AUTH_LOGIN)])) is True


def test_push_events_returns_false_on_500():
    response = MagicMock(status_code=500, text="boom")

    with patch("events_client.httpx.AsyncClient") as mock_http:
        mock_http.return_value.__aenter__.return_value.post = AsyncMock(
            return_value=response
        )
        assert asyncio.run(push_events([_event(EventType.ERROR)])) is False


def test_push_events_returns_false_on_network_error():
    with patch("events_client.httpx.AsyncClient") as mock_http:
        mock_http.return_value.__aenter__.return_value.post = AsyncMock(
            side_effect=Exception("down")
        )
        assert asyncio.run(push_events([_event(EventType.ERROR)])) is False


def test_push_events_serializes_timestamp_nanos():
    timestamp = datetime(2026, 12, 13, tzinfo=timezone.utc)
    response = MagicMock(status_code=204)

    with patch("events_client.httpx.AsyncClient") as mock_http:
        post = AsyncMock(return_value=response)
        mock_http.return_value.__aenter__.return_value.post = post
        asyncio.run(push_events([_event(EventType.PAGE_VIEW, timestamp)]))

    row = post.call_args.kwargs["json"]["streams"][0]["values"][0]
    assert row[0] == str(int(timestamp.timestamp() * 1_000_000_000))
    assert json.loads(row[1])["type"] == EventType.PAGE_VIEW.value
