import copy
import inspect
from unittest.mock import MagicMock

import main


def test_helper_is_module_level_typed_and_documented():
    helper = getattr(main, "build_backfill_updates", None)

    assert helper is main.build_backfill_updates
    assert callable(helper)
    assert helper.__doc__ and helper.__doc__.strip()
    signature = inspect.signature(helper)
    assert signature.return_annotation is not inspect.Signature.empty
    assert "stories" in signature.parameters
    assert signature.parameters["stories"].annotation is not inspect.Parameter.empty


def test_helper_returns_records_with_missing_none_empty_or_whitespace_acceptance_criteria():
    stories = [
        {"id": "S-1"},
        {"id": "S-2", "acceptance_criteria": None},
        {"id": "S-3", "acceptance_criteria": ""},
        {"id": "S-4", "acceptance_criteria": "   \t\n"},
        {"id": "S-5", "acceptance_criteria": []},
        {"id": "S-6", "acceptance_criteria": ["", "  "]},
        {"id": "S-7", "acceptance_criteria": "Given/When/Then"},
        {"id": "S-8", "acceptance_criteria": "  Done  "},
        {"id": "S-9", "acceptance_criteria": ["Done"]},
        {"id": "S-10", "acceptance_criteria": ["", "Done"]},
        "not-a-story",
        None,
    ]
    snapshot = copy.deepcopy(stories)

    result = main.build_backfill_updates(stories)

    assert [story["id"] for story in result] == [
        "S-1",
        "S-2",
        "S-3",
        "S-4",
        "S-5",
        "S-6",
    ]
    assert stories == snapshot
    assert result is not stories
    assert all(isinstance(story, dict) and story.get("id") for story in result)


def test_helper_excludes_records_with_non_empty_acceptance_criteria():
    stories = [
        {"id": "S-1", "acceptance_criteria": "Done"},
        {"id": "S-2", "acceptance_criteria": ["Done"]},
        {"id": "S-3", "acceptance_criteria": (" ", "Done")},
    ]

    assert main.build_backfill_updates(stories) == []
    assert main.build_backfill_updates([]) == []


def test_helper_queries_story_partition_when_stories_omitted(monkeypatch):
    query = MagicMock(
        return_value=[
            {"app": "story", "id": "S-1", "acceptance_criteria": ""},
            {"app": "story", "id": "S-2", "acceptance_criteria": "Done"},
            {"app": "story", "id": "S-3", "acceptance_criteria": "   "},
            {"app": "story", "id": "S-4"},
        ]
    )
    monkeypatch.setattr(main.dynamo, "query", query)

    result = main.build_backfill_updates()

    query.assert_called_once_with(
        main.settings.dynamo_table_name,
        key_condition_expression="app = :app",
        expression_attr_values={":app": "story"},
    )
    assert [story["id"] for story in result] == ["S-1", "S-3", "S-4"]


def test_helper_uses_supplied_stories_without_querying_dynamo(monkeypatch):
    query = MagicMock()
    monkeypatch.setattr(main.dynamo, "query", query)

    main.build_backfill_updates([{"id": "S-1"}])
    main.build_backfill_updates([])

    query.assert_not_called()
