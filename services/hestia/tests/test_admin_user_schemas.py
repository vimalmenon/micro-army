from pydantic import BaseModel

import sophia_models
import user_models


def test_admin_user_schemas_exist_as_basemodels():
    for module in (user_models, sophia_models):
        for name in ("UserCreate", "UserUpdate", "UserRead", "UserListResponse"):
            model = getattr(module, name)
            assert issubclass(model, BaseModel), f"{module.__name__}.{name}"


def test_admin_user_schema_fields_are_snake_case():
    for module in (user_models, sophia_models):
        for name in ("UserCreate", "UserUpdate", "UserRead", "UserListResponse"):
            model = getattr(module, name)
            for field in model.model_fields:
                assert field == field.lower() and "-" not in field


def test_user_read_has_iso_timestamp_strings():
    for module in (user_models, sophia_models):
        read = module.UserRead(
            id="user-1",
            email="user@example.com",
            name="Example User",
            created_at="2026-12-18T12:00:00+00:00",
            updated_at="2026-12-18T13:00:00+00:00",
        )
        payload = read.model_dump()
        assert payload["id"] == "user-1"
        assert payload["email"] == "user@example.com"
        assert payload["name"] == "Example User"
        assert payload["active"] is True
        assert payload["created_at"] == "2026-12-18T12:00:00+00:00"
        assert payload["updated_at"] == "2026-12-18T13:00:00+00:00"
        assert isinstance(read.created_at, str)
        assert isinstance(read.updated_at, str)
        assert "2026-12-18T12:00:00+00:00" in read.model_dump_json()


def test_user_create_update_and_list_response_instantiate():
    for module in (user_models, sophia_models):
        create = module.UserCreate(email="new@example.com", name="New User")
        assert create.email == "new@example.com"
        assert create.active is True
        update = module.UserUpdate(email="changed@example.com")
        assert update.model_dump(exclude_unset=True) == {"email": "changed@example.com"}

    for module, read_model in (
        (user_models, user_models.UserRead),
        (sophia_models, sophia_models.UserRead),
    ):
        read = read_model(
            id="user-1",
            email="user@example.com",
            name="Example User",
            created_at="2026-12-18T12:00:00+00:00",
            updated_at="2026-12-18T13:00:00+00:00",
        )
        response = module.UserListResponse(items=[read])
        assert response.items == [read]
        assert "items" in response.model_dump()
