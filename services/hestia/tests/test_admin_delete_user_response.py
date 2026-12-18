from pydantic import BaseModel

from sophia_models import AdminDeleteUser, AdminDeleteUserResponse, DeleteUserResponse


def test_admin_delete_user_response_is_pydantic_model():
    assert issubclass(AdminDeleteUserResponse, BaseModel)
    assert AdminDeleteUser is AdminDeleteUserResponse
    assert issubclass(AdminDeleteUserResponse, DeleteUserResponse)


def test_admin_delete_user_response_snake_case_fields():
    fields = set(AdminDeleteUserResponse.model_fields)
    assert {"username", "deleted"} <= fields
    assert all(field == field.lower() and "-" not in field for field in fields)


def test_admin_delete_user_response_instantiates_with_confirmation():
    response = AdminDeleteUserResponse(username="alice", deleted=True)
    assert response.username == "alice"
    assert response.deleted is True
    assert response.model_dump() == {"username": "alice", "deleted": True}
    assert AdminDeleteUser(username="bob").model_dump() == {
        "username": "bob",
        "deleted": True,
    }
