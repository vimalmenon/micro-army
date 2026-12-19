import inspect
from datetime import datetime, timezone

import models


def test_build_main_story_wrapper_has_app_id_key_and_defaults():
    item = models.build_main_story_wrapper("po", "wrapper")

    assert set(item) == {
        "app",
        "id",
        "identifier",
        "title",
        "main_story",
        "acceptance_criteria",
        "created_at",
        "updated_at",
    }
    assert (item["app"], item["id"]) == ("po", "wrapper")
    assert item["identifier"] == item["id"]
    assert item["title"] == "Main story wrapper"
    assert item["main_story"] is True
    assert item["acceptance_criteria"] == ""


def test_build_main_story_wrapper_timestamps_are_utc_iso():
    item = models.build_main_story_wrapper("po", "wrapper")

    for key in ("created_at", "updated_at"):
        assert datetime.fromisoformat(item[key]).tzinfo == timezone.utc
    assert item["created_at"] == item["updated_at"]


def test_build_main_story_wrapper_preserves_overrides():
    created = "2026-12-18T09:00:00+00:00"
    updated = "2026-12-18T10:00:00+00:00"

    item = models.build_main_story_wrapper(
        "po",
        "wrapper",
        title="Custom wrapper",
        acceptance_criteria="Group related stories",
        created_at=created,
    )

    assert item["title"] == "Custom wrapper"
    assert item["acceptance_criteria"] == "Group related stories"
    assert item["created_at"] == item["updated_at"] == created
    assert datetime.fromisoformat(item["updated_at"]).tzinfo == timezone.utc

    item = models.build_main_story_wrapper(
        "po", "wrapper", created_at=created, updated_at=updated
    )
    assert (item["created_at"], item["updated_at"]) == (created, updated)


def test_build_main_story_wrapper_is_module_level_helper():
    assert inspect.isfunction(models.build_main_story_wrapper)
    assert models.build_main_story_wrapper.__module__ == "models"
