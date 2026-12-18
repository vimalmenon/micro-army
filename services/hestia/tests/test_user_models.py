from datetime import datetime

import pytest
from pydantic import ValidationError
from user_models import ListResponse, User, UserCreate, UserUpdate


def _sample_user() -> User:
    return User(
        id="user-1",
        email="user@example.com",
        name="Example User",
        created_at=datetime(2026, 12, 18, 12, 0, 0),
        updated_at=datetime(2026, 12, 18, 13, 0, 0),
    )


def test_user_dump_has_exact_fields():
    assert _sample_user().model_dump() == {
        "id": "user-1",
        "email": "user@example.com",
        "name": "Example User",
        "active": True,
        "created_at": datetime(2026, 12, 18, 12, 0, 0),
        "updated_at": datetime(2026, 12, 18, 13, 0, 0),
    }


def test_user_serializes_timestamps_as_iso_8601():
    data = _sample_user().model_dump(mode="json")

    assert data["created_at"] == "2026-12-18T12:00:00"
    assert data["updated_at"] == "2026-12-18T13:00:00"


@pytest.mark.parametrize(
    "payload", [{"email": "user@example.com"}, {"name": "Example User"}]
)
def test_user_create_requires_email_and_name(payload):
    with pytest.raises(ValidationError):
        UserCreate(**payload)


def test_user_create_defaults_to_active():
    assert UserCreate(email="user@example.com", name="Example User").active is True


def test_user_update_accepts_empty_payload():
    assert UserUpdate.model_validate({}).model_dump(exclude_unset=True) == {}


@pytest.mark.parametrize(
    "payload", [{"email": "new@example.com"}, {"name": "New Name"}, {"active": False}]
)
def test_user_update_includes_only_provided_fields(payload):
    update = UserUpdate.model_validate(payload)

    assert update.model_dump(exclude_unset=True) == payload


def test_list_response_defaults_to_empty():
    assert ListResponse().items == []


def test_list_response_round_trips_user():
    user = _sample_user()
    response = ListResponse(items=[user])
    restored = ListResponse.model_validate_json(response.model_dump_json())

    assert response.items[0].model_dump() == user.model_dump()
    assert restored.items[0].model_dump() == user.model_dump()
