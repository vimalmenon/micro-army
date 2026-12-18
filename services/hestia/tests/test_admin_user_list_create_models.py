import importlib

from pydantic import BaseModel


def test_sophia_models_imports_cleanly():
    assert importlib.import_module("sophia_models") is not None


def test_admin_user_item_snake_case_iso_fields_and_instantiation():
    from sophia_models import AdminUserItem, AdminUserListItem

    assert AdminUserItem is AdminUserListItem
    assert issubclass(AdminUserListItem, BaseModel)
    fields = set(AdminUserListItem.model_fields)
    assert {"username", "email", "groups", "created_at", "updated_at"} <= fields
    assert all(f == f.lower() and "-" not in f for f in fields)
    item = AdminUserListItem(
        username="alice",
        email="alice@example.com",
        created_at="2026-12-18T12:00:00+00:00",
        updated_at="2026-12-18T13:00:00+00:00",
    )
    payload = item.model_dump()
    assert payload["created_at"] == "2026-12-18T12:00:00+00:00"
    assert payload["updated_at"] == "2026-12-18T13:00:00+00:00"


def test_create_user_request_and_list_response_shape():
    from sophia_models import (
        AdminUserListResponse,
        AdminUserListItem,
        CreateUserRequest,
    )

    request = CreateUserRequest(email="new@example.com", groups=["operators"])
    assert request.email == "new@example.com"
    assert request.groups == ["operators"]
    item = AdminUserListItem(username="alice")
    response = AdminUserListResponse(items=[item])
    dumped = response.model_dump()
    assert list(dumped) == ["items", "total"]
    assert dumped["items"][0]["username"] == "alice"
    assert dumped["total"] == 0
