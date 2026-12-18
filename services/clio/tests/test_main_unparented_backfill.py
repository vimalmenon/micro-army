import inspect
from unittest.mock import MagicMock

import main


def test_helper_is_module_level_typed_and_documented():
    helper = getattr(main, "build_unparented_stories_backfill", None)

    assert helper is main.build_unparented_stories_backfill
    assert callable(helper)
    assert helper.__doc__ and helper.__doc__.strip()
    signature = inspect.signature(helper)
    assert signature.return_annotation is not inspect.Signature.empty
    assert "stories" in signature.parameters
    assert signature.parameters["stories"].annotation is not inspect.Parameter.empty


def test_helper_includes_records_with_missing_or_empty_parent():
    stories = [
        {"id": "S-1", "title": "No parent key"},
        {"id": "S-2", "title": "Parent None", "parent": None},
        {"id": "S-3", "title": "Parent empty", "parent": ""},
        {"id": "S-4", "title": "Parent blank", "parent": "   "},
        "not-a-dict",
    ]

    result = main.build_unparented_stories_backfill(stories)

    assert [story["id"] for story in result] == ["S-1", "S-2", "S-3", "S-4"]


def test_helper_excludes_records_with_non_empty_parent():
    stories = [
        {"id": "S-1", "parent": "COM-1"},
        {"id": "S-2", "parent": " MAIN-2 "},
        {"id": "S-3"},
    ]

    result = main.build_unparented_stories_backfill(stories)

    assert [story["id"] for story in result] == ["S-3"]


def test_helper_queries_story_partition_when_stories_omitted(monkeypatch):
    query = MagicMock(
        return_value=[
            {"app": "story", "id": "S-1", "parent": ""},
            {"app": "story", "id": "S-2", "parent": "MAIN-1"},
            {"app": "story", "id": "S-3"},
        ]
    )
    monkeypatch.setattr(main.dynamo, "query", query)

    result = main.build_unparented_stories_backfill()

    query.assert_called_once_with(
        main.settings.dynamo_table_name,
        key_condition_expression="app = :app",
        expression_attr_values={":app": "story"},
    )
    assert [story["id"] for story in result] == ["S-1", "S-3"]
