import pytest
from pydantic import ValidationError
from sophia_models import (
    Agent,
    AgentListResponse,
    BurndownResponse,
    CreateUserRequest,
    DeleteUserResponse,
    GroupListItem,
    GroupListResponse,
    RoleAssignmentRequest,
    UserListItem,
    UserListResponse,
)


def test_user_list_item_defaults():
    assert UserListItem(username="alice").model_dump() == {
        "username": "alice",
        "email": None,
        "status": "CONFIRMED",
        "enabled": True,
        "groups": [],
        "created_at": None,
        "last_modified_at": None,
    }


def test_user_list_response_serialization():
    item = UserListItem(
        username="alice",
        email="alice@example.com",
        status="FORCE_CHANGE_PASSWORD",
        enabled=False,
        groups=["operators"],
        created_at="2026-01-01T00:00:00Z",
    )

    assert UserListResponse().model_dump() == {"items": [], "total": 0}
    assert UserListResponse(items=[item], total=2).model_dump() == {
        "items": [item.model_dump()],
        "total": 2,
    }


def test_create_user_request_defaults():
    assert CreateUserRequest(email="alice@example.com").model_dump() == {
        "email": "alice@example.com",
        "temporary_password": None,
        "groups": [],
        "message_action": "SUPPRESS",
    }


def test_create_user_request_with_optional_fields():
    request = CreateUserRequest(
        email="alice@example.com",
        temporary_password="Example-Temp-123!",
        groups=["operators"],
        message_action="RESEND",
    )

    assert request.model_dump() == {
        "email": "alice@example.com",
        "temporary_password": "Example-Temp-123!",
        "groups": ["operators"],
        "message_action": "RESEND",
    }


def test_delete_user_response_defaults():
    assert DeleteUserResponse(username="alice").model_dump() == {
        "username": "alice",
        "deleted": True,
    }


def test_role_assignment_request_serialization():
    assert RoleAssignmentRequest(
        username="alice", group_name="operators"
    ).model_dump() == {
        "username": "alice",
        "group_name": "operators",
        "action": "add",
    }
    assert RoleAssignmentRequest(
        username="alice", group_name="operators", action="remove"
    ).model_dump() == {
        "username": "alice",
        "group_name": "operators",
        "action": "remove",
    }


def test_group_list_item_defaults():
    assert GroupListItem(group_name="operators").model_dump() == {
        "group_name": "operators",
        "description": "",
        "precedence": 0,
        "created_at": None,
        "last_modified_at": None,
    }


def test_group_list_response_serialization():
    item = GroupListItem(
        group_name="operators",
        description="Service operators",
        precedence=10,
        last_modified_at="2026-01-02T00:00:00Z",
    )

    assert GroupListResponse().model_dump() == {"items": [], "total": 0}
    assert GroupListResponse(items=[item], total=2).model_dump() == {
        "items": [item.model_dump()],
        "total": 2,
    }


@pytest.mark.parametrize("username", ["", "x" * 129])
def test_user_models_reject_invalid_username(username):
    with pytest.raises(ValidationError):
        UserListItem(username=username)

    with pytest.raises(ValidationError):
        RoleAssignmentRequest(username=username, group_name="operators")


@pytest.mark.parametrize("group_name", ["", "x" * 129])
def test_group_models_reject_invalid_group_name(group_name):
    with pytest.raises(ValidationError):
        GroupListItem(group_name=group_name)

    with pytest.raises(ValidationError):
        RoleAssignmentRequest(username="alice", group_name=group_name)


@pytest.mark.parametrize("email", ["", "ab"])
def test_create_user_request_rejects_short_email(email):
    with pytest.raises(ValidationError):
        CreateUserRequest(email=email)


def test_create_user_request_rejects_invalid_message_action():
    with pytest.raises(ValidationError):
        CreateUserRequest.model_validate(
            {"email": "alice@example.com", "message_action": "SEND"}
        )


def test_role_assignment_request_rejects_invalid_action():
    with pytest.raises(ValidationError):
        RoleAssignmentRequest.model_validate(
            {"username": "alice", "group_name": "operators", "action": "delete"}
        )


def test_burndown_response_eta_fields_are_optional_with_none_defaults():
    model = BurndownResponse()
    dumped = model.model_dump()
    assert dumped == {
        "start": None,
        "end": None,
        "total": 0,
        "remaining": 0,
        "completed": 0,
        "points": [],
        "empty": False,
        "projected_days_to_finish": None,
        "projected_finish_date": None,
        "rate_basis": None,
    }
    fields = BurndownResponse.model_fields
    assert fields["projected_days_to_finish"].annotation == int | None
    assert fields["projected_finish_date"].annotation == str | None
    assert fields["rate_basis"].annotation == str | None


def test_burndown_response_accepts_populated_eta_fields():
    model = BurndownResponse(
        projected_days_to_finish=4,
        projected_finish_date="2026-12-22",
        rate_basis="7-day",
    )
    dumped = model.model_dump()
    assert dumped["projected_days_to_finish"] == 4
    assert dumped["projected_finish_date"] == "2026-12-22"
    assert dumped["rate_basis"] == "7-day"
    assert model.total == 0
    assert model.remaining == 0
    assert model.completed == 0
    assert model.points == []
    assert model.empty is False


def test_burndown_response_existing_field_defaults_are_unchanged():
    fields = BurndownResponse.model_fields
    defaults = {
        "start": None,
        "end": None,
        "total": 0,
        "remaining": 0,
        "completed": 0,
        "points": [],
        "empty": False,
    }
    assert {name: fields[name].default for name in defaults} == defaults


def test_agent_defaults():
    agent = Agent(id="po", name="Product Owner", role="Backlog ownership")

    assert agent.model_dump() == {
        "id": "po",
        "name": "Product Owner",
        "role": "Backlog ownership",
        "reports_to": None,
        "created_at": None,
        "updated_at": None,
    }


def test_agent_full():
    fields = {
        "id": "po",
        "name": "Product Owner",
        "role": "Backlog ownership",
        "reports_to": "oracle",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-02T00:00:00Z",
    }

    assert Agent(**fields).model_dump() == fields


def test_agent_rejects_missing_required():
    with pytest.raises(ValidationError) as exc_info:
        Agent(name="X")

    assert {error["loc"] for error in exc_info.value.errors()} == {
        ("id",),
        ("role",),
    }


def test_agent_list_response():
    agent = Agent(id="po", name="Product Owner", role="Backlog ownership")

    assert AgentListResponse().model_dump() == {"items": []}
    assert AgentListResponse(items=[agent]).model_dump() == {
        "items": [agent.model_dump()],
    }


def test_backlog_item_exposes_grooming_timestamps():
    from sophia_models import BacklogItem

    item = BacklogItem(
        identifier="COM-1",
        title="Groom me",
        grooming_started_at="2026-12-19T05:52:29+00:00",
        grooming_completed_at="2026-12-19T06:10:00+00:00",
    )

    dumped = item.model_dump()
    assert dumped["grooming_started_at"] == "2026-12-19T05:52:29+00:00"
    assert dumped["grooming_completed_at"] == "2026-12-19T06:10:00+00:00"


def test_in_progress_item_exposes_grooming_timestamps():
    from sophia_models import InProgressItem

    item = InProgressItem(
        identifier="COM-1",
        title="Working it",
        grooming_started_at="2026-12-19T05:52:29+00:00",
        grooming_completed_at=None,
    )

    dumped = item.model_dump()
    assert dumped["grooming_started_at"] == "2026-12-19T05:52:29+00:00"
    assert dumped["grooming_completed_at"] is None
