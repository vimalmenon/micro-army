import asyncio
import json
from unittest.mock import AsyncMock, patch

from activity import query_activity
from src.main import app


def test_activity_route_registered():
    assert "/api/v1/activity" in {r.path for r in app.routes}


def test_query_activity_filters_and_orders_events():
    entries = [
        {
            "ts": 100,
            "line": json.dumps(
                {
                    "type": "page_view",
                    "user": {"email": "admin@example.com"},
                    "page": "/dashboard",
                }
            ),
        },
        {
            "ts": 200,
            "line": json.dumps(
                {
                    "type": "interaction",
                    "user": {"username": "AdminUser"},
                    "page": "/dashboard/settings",
                }
            ),
        },
        {
            "ts": 300,
            "line": json.dumps(
                {
                    "type": "error",
                    "user": {"id": "other-user"},
                    "page": "/dashboard",
                }
            ),
        },
    ]

    with patch("activity.query_log_entries", new=AsyncMock(return_value=entries)) as query:
        result = asyncio.run(query_activity("admin", "page_view", "dashboard", 60, 10))

    assert result["query"] == '{app="helios", type="page_view"}'
    assert [event["ts"] for event in result["events"]] == [200, 100]
    assert result["total"] == 2
    query.assert_awaited_once_with(result["query"], 10, 60)


def test_query_activity_escapes_type_selector():
    with patch("activity.query_log_entries", new=AsyncMock(return_value=[])) as query:
        result = asyncio.run(query_activity(None, 'a"\\b', None, 60, 10))

    assert result["query"] == '{app="helios", type="a\\"\\\\b"}'
    query.assert_awaited_once_with(result["query"], 10, 60)


def test_query_activity_fails_soft():
    with patch(
        "activity.query_log_entries",
        new=AsyncMock(side_effect=Exception("boom")),
    ):
        result = asyncio.run(query_activity(None, None, None, 60, 10))

    assert result["total"] == 0


def test_activity_route_returns_response_shape(client, admin_headers):
    payload = {
        "events": [
            {
                "type": "page_view",
                "page": "/dashboard",
                "ts": 123,
            }
        ],
        "query": '{app="helios"}',
        "total": 1,
    }
    with patch("src.main.query_activity", new=AsyncMock(return_value=payload)):
        response = client.get("/api/v1/activity", headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == payload
