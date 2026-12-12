from datetime import datetime

import pytest
from pydantic import ValidationError

from event_schema import (
    EventIngestRequest,
    EventIngestResponse,
    EventType,
    EventUser,
    UserActivityEvent,
)


def test_event_type_enumerates_all_values():
    assert [event.value for event in EventType] == [
        "auth_login",
        "auth_logout",
        "page_view",
        "interaction",
        "error",
        "session_end",
        "session_close",
    ]


def test_page_view_event_round_trips_user_and_timestamp():
    event = UserActivityEvent.model_validate(
        {
            "type": "page_view",
            "user": {"email": "user@example.com"},
            "timestamp": "2026-12-13T02:16:34Z",
        }
    )

    assert event.type is EventType.PAGE_VIEW
    assert isinstance(event.user, EventUser)
    assert event.user.email == "user@example.com"
    assert isinstance(event.timestamp, datetime)
    assert event.timestamp.tzinfo is not None


def test_unknown_event_type_raises_validation_error():
    with pytest.raises(ValidationError):
        UserActivityEvent(type="unknown")


def test_auth_event_carries_outcome():
    event = UserActivityEvent(
        type="auth_login",
        user={"id": "user-123"},
        outcome="success",
    )

    assert event.outcome == "success"
    assert event.user.id == "user-123"


def test_event_outcome_defaults_to_none():
    event = UserActivityEvent(type="page_view")

    assert event.outcome is None


def test_page_view_event_carries_referrer():
    event = UserActivityEvent(
        type=EventType.PAGE_VIEW,
        page="/dashboard",
        referrer="/",
    )

    assert event.referrer == "/"
    assert event.page == "/dashboard"


def test_event_referrer_defaults_to_none():
    event = UserActivityEvent(type="page_view")

    assert event.referrer is None


def test_error_event_carries_message_and_stack():
    event = UserActivityEvent(
        type=EventType.ERROR,
        message="Request failed",
        stack="Traceback...",
    )

    assert event.message == "Request failed"
    assert event.stack == "Traceback..."


def test_event_ingest_request_accepts_non_empty_batch():
    request = EventIngestRequest(
        events=[
            {"type": EventType.PAGE_VIEW},
            {"type": EventType.INTERACTION},
        ]
    )

    assert len(request.events) == 2


def test_empty_event_batch_raises_validation_error():
    with pytest.raises(ValidationError):
        EventIngestRequest(events=[])


def test_event_ingest_response_defaults_rejected_to_zero():
    response = EventIngestResponse(accepted=1)

    assert response.rejected == 0
