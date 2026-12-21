from unittest.mock import AsyncMock

import pytest

import po
import story_templates as store
from athena_client import UpstreamError

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def kv(monkeypatch):
    items = {}

    async def put(app, item_id, **fields):
        item = {"app": app, "id": item_id, **fields}
        items[app, item_id] = item
        return item

    for name, fn in {
        "get_item": lambda app, item_id: items.get((app, item_id)),
        "put_item": put,
        "query_items": lambda app, **_: [
            item for (namespace, _), item in items.items() if namespace == app
        ],
    }.items():
        monkeypatch.setattr(store, name, AsyncMock(side_effect=fn))
    return items


async def test_virtual_default_and_normalized_stored_versions(kv):
    default = await store.get_template("default")
    assert default == {
        "id": "default",
        "version": 1,
        "version_id": "default@v1",
        "name": store.DEFAULT_TEMPLATE_NAME,
        "description": store.DEFAULT_TEMPLATE_DESCRIPTION,
        "content": store.DEFAULT_TEMPLATE_CONTENT,
        "history": [],
        "created_at": None,
        "updated_at": None,
        "created_by": "system",
    }
    assert [
        line for line in default["content"].splitlines() if line.startswith("#")
    ] == [
        "## 1. Context",
        "## 2. Acceptance Criteria",
        "## 3. Test Plan",
        "## 4. Definition of Done",
        "## 5. Dependencies",
    ]
    assert await store.get_template("unknown") is None
    store.put_item.assert_not_awaited()

    kv[store.TEMPLATE_APP, "default"] = {
        "id": "default",
        "app": store.TEMPLATE_APP,
        "internal": True,
        "version": "3",
        "name": "Stored default",
        "history": [{"version": "2", "name": "Older"}, None, {"version": "1"}],
    }
    current = await store.get_template("default")
    assert current["version"] == 3
    assert current["version_id"] == "default@v3"
    assert "app" not in current and "internal" not in current
    assert [
        (entry["version"], entry["version_id"]) for entry in current["history"]
    ] == [(1, "default@v1"), (2, "default@v2")]
    assert await store.list_templates() == [current]


async def test_create_and_update_independent_templates(kv):
    assert store.slugify_template_id(" !!! ") == "template"
    first = await store.create_template(
        name="  Team's QA  ", content="  v1  ", description="old", created_by="operator"
    )
    assert first["id"] == "team-s-qa"
    assert first["version_id"] == "team-s-qa@v1"
    assert first["version"] == 1 and first["history"] == []
    assert first["name"] == "Team's QA" and first["content"] == "v1"
    assert first["created_at"] == first["updated_at"]
    assert kv[store.TEMPLATE_APP, first["id"]]["version_id"] == first["version_id"]
    other = await store.create_template("a_team", name="Other", content="Other")
    assert [item["id"] for item in await store.list_templates()] == [
        "a_team",
        "default",
        "team-s-qa",
    ]

    second = await store.update_template(
        first["id"], name="Renamed", description="", content="v2", expected_version=1
    )
    assert second["version"] == 2 and second["version_id"] == "team-s-qa@v2"
    assert second["created_at"] == first["created_at"]
    assert second["created_by"] == "operator" and second["description"] == ""
    assert await store.get_template(other["id"]) == other
    archived = {
        key: value
        for key, value in first.items()
        if key not in ("id", "created_by", "history")
    }
    assert second["history"] == [archived]
    versions = await store.list_template_versions(first["id"])
    assert (versions["current_version"], versions["current_version_id"]) == (
        2,
        second["version_id"],
    )
    assert versions["items"][0] == await store.get_template_version(first["id"], 2)
    assert versions["items"][0]["is_current"] is True
    assert versions["items"][1] == {"is_current": False, **archived}
    assert versions["items"][1] == await store.get_template_version(first["id"], 1)
    assert await store.get_template_version(first["id"], "1") is None
    assert await store.get_template_version(first["id"], 3) is None

    third = await store.update_template(first["id"], description="only description")
    assert [entry["version"] for entry in third["history"]] == [1, 2]
    assert third["name"] == "Renamed" and third["content"] == "v2"


async def test_template_validation_and_missing_items(kv):
    for template_id in ("", "Not-valid", "-prefix", "a" * 65, "a\n"):
        with pytest.raises(ValueError, match="invalid template id"):
            await store.create_template(template_id, name="Name", content="Body")
    with pytest.raises(ValueError, match="name must not be blank"):
        await store.create_template(name=" ", content="Body")
    with pytest.raises(ValueError, match="content must not be blank"):
        await store.create_template(name="Name", content="\n")
    with pytest.raises(store.TemplateExistsError):
        await store.create_template("default", name="Duplicate", content="Body")
    for changes in ({}, {"name": " "}, {"content": "\t"}):
        with pytest.raises(ValueError):
            await store.update_template("default", **changes)
    with pytest.raises(store.TemplateVersionConflict) as conflict:
        await store.update_template("default", content="v2", expected_version=0)
    assert (conflict.value.expected, conflict.value.actual) == (0, 1)
    with pytest.raises(store.TemplateNotFoundError):
        await store.update_template("missing", content="Body")
    with pytest.raises(store.TemplateNotFoundError):
        await store.list_template_versions("missing")
    assert await store.get_template_version("missing", 1) is None
    store.put_item.assert_not_awaited()

    # Materializing the default still archives its virtual first version.
    store.put_item.side_effect = None
    store.put_item.return_value = None
    updated = await store.update_template("default", content="New default")
    assert updated["version_id"] == "default@v2"
    assert updated["created_at"] is None
    assert updated["history"][0]["content"] == store.DEFAULT_TEMPLATE_CONTENT


async def test_usage_and_analytics(kv):
    await store.create_template("team", name="Team", content="Body")
    default_usage = await store.get_template_usage("default")
    assert default_usage == {
        "id": "default",
        "uses": 0,
        "field_edit_counts": {},
        "total_field_edits": 0,
        "last_used_at": None,
        "last_edited_at": None,
        "updated_at": None,
    }
    kv[store.USAGE_APP, "team"] = {
        "id": "team",
        "uses": "2",
        "total_field_edits": "1",
        "field_edit_counts": {"title": "1"},
    }
    used = await store.record_template_use("team", count=3)
    assert used["uses"] == 5
    assert used["last_used_at"] == used["updated_at"] and used["last_used_at"]
    edited = await store.record_template_field_edits(
        "team", [" Test Plan ", "test-plan", "", "Zebra", "title"]
    )
    assert edited["field_edit_counts"] == {"title": 2, "zebra": 1, "test_plan": 1}
    assert edited["total_field_edits"] == 4
    assert edited["last_edited_at"] == edited["updated_at"] and edited["last_edited_at"]
    assert edited["last_used_at"] == used["last_used_at"]
    await store.record_template_field_edits("team", ["Title"])
    for count in (0, -1, "2", True):
        with pytest.raises(ValueError, match="count"):
            await store.record_template_use("team", count=count)
    with pytest.raises(ValueError, match="fields are required"):
        await store.record_template_field_edits("team", ["  "])
    with pytest.raises(store.TemplateNotFoundError):
        await store.record_template_use("missing")
    with pytest.raises(store.TemplateNotFoundError):
        await store.record_template_field_edits("missing", ["title"])
    with pytest.raises(store.TemplateNotFoundError):
        await store.get_template_analytics("missing")

    team = await store.get_template_analytics("team")
    assert team["uses"] == 5
    assert team["field_edit_counts"] == {"title": 3, "test_plan": 1, "zebra": 1}
    assert team["most_edited_fields"] == [
        {"field": "title", "count": 3},
        {"field": "test_plan", "count": 1},
        {"field": "zebra", "count": 1},
    ]
    kv[store.USAGE_APP, "orphan"] = {"id": "orphan", "uses": "50"}
    aggregate = await store.get_template_analytics()
    assert aggregate["generated_at"]
    assert aggregate["total"] == 2
    assert aggregate["totals"] == {"templates": 2, "uses": 5, "total_field_edits": 5}
    default, actual_team = aggregate["items"]
    assert actual_team == team
    assert default["id"] == "default" and default["uses"] == 0
    assert default["most_edited_fields"] == []


@pytest.fixture
def generation(monkeypatch):
    result = '{"title":"A story","description":"An outcome","priority":2}'
    mocks = {
        name: AsyncMock(return_value=value)
        for name, value in {
            "get_backlog": [],
            "get_focus": None,
            "generate_text": result,
            "review_and_refine_story": {"description": "Refined outcome"},
            "create_issue": {"identifier": "COM-900", "url": "u"},
            "classify_story_on_create": None,
            "get_article": {"content": "Wiki fallback sections"},
        }.items()
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(po, name, mock)
    return mocks


@pytest.mark.parametrize("source", ["suggested_story", "create_from_input"])
async def test_generation_uses_selected_template(monkeypatch, generation, source):
    get = AsyncMock(
        side_effect=[
            {"content": "  Team v2 sections  ", "version": 2, "version_id": "team@v2"},
            {"content": "Team v3 sections", "version": 3, "version_id": "team@v3"},
        ]
    )
    record = AsyncMock()
    monkeypatch.setattr(po.story_templates, "get_template", get)
    monkeypatch.setattr(po.story_templates, "record_template_use", record)
    if source == "suggested_story":
        result = await po.suggest_story(template_id="team")
        assert result["description"] == "Refined outcome" and not result["duplicate"]
    else:
        result = await po.create_story_from_input(
            "A stakeholder request", template_id="team"
        )
        generation["classify_story_on_create"].assert_awaited_once()
        assert result["identifier"] == "COM-900"
    assert "Team v2 sections" in generation["generate_text"].await_args.args[0]
    assert (
        result["template_id"],
        result["template_version"],
        result["template_version_id"],
    ) == (
        "team",
        2,
        "team@v2",
    )
    assert result["title"] == "A story" and result["priority"] == 2
    generation["get_article"].assert_not_awaited()
    get.assert_awaited_once_with("team")
    record.assert_awaited_once_with("team", source=source)


async def test_generation_falls_back_to_wiki_and_survives_usage_failure(
    monkeypatch, generation
):
    error = UpstreamError("Clio offline")
    get = AsyncMock(side_effect=error)
    record = AsyncMock(side_effect=error)
    monkeypatch.setattr(po.story_templates, "get_template", get)
    monkeypatch.setattr(po.story_templates, "record_template_use", record)
    result = await po.suggest_story()
    assert result["title"] == "A story"
    assert "Wiki fallback sections" in generation["generate_text"].await_args.args[0]
    generation["get_article"].assert_awaited_once_with("pm-story-template")
    get.assert_awaited_once_with("default")
    record.assert_awaited_once_with("default", source="suggested_story")
    assert (
        result["template_id"],
        result["template_version"],
        result["template_version_id"],
    ) == (
        "default",
        None,
        None,
    )
