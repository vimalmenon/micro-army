import asyncio
import inspect
import logging
from datetime import date
from unittest.mock import AsyncMock, patch

import main
import pytest

DAY = date(2026, 12, 18)
TITLE = "Retro — 2026-12-18"
STORY_ID = "retro:2026-12-18"


@pytest.mark.parametrize(
    "helper", [main.find_daily_retro_story, main.find_existing_retro_story]
)
def test_lookup_helpers_are_typed_and_documented(helper):
    signature = inspect.signature(helper)
    assert helper.__name__.startswith("find_")
    assert inspect.getdoc(helper)
    for name in ("day", "app", "id_"):
        assert signature.parameters[name].annotation is not inspect.Parameter.empty
    assert signature.return_annotation is not inspect.Signature.empty


def test_find_daily_retro_story_by_app_and_id(mock_clio):
    story = {
        "app": "retro",
        "id": STORY_ID,
        "title": TITLE,
        "labels": ["retro:daily", "backend"],
        "description": "Daily retrospective",
    }
    mock_clio.store[("other", STORY_ID)] = {**story, "app": "other"}
    mock_clio.store[("retro", "wrong-date")] = {
        **story,
        "id": "wrong-date",
        "title": "Retro — 2026-12-17",
    }
    mock_clio.store[("retro", "missing-label")] = {
        "app": "retro",
        "id": "missing-label",
        "title": TITLE,
    }
    mock_clio.store[("retro", "wrong-label")] = {
        **story,
        "id": "wrong-label",
        "labels": ["retro:daily-extra"],
    }
    mock_clio.store[("retro", STORY_ID)] = story

    assert asyncio.run(main.find_daily_retro_story(DAY)) == story
    assert asyncio.run(main.find_daily_retro_story("2026-12-18")) == story
    assert (
        asyncio.run(main.find_daily_retro_story(DAY, app="retro", id_=STORY_ID))
        == story
    )
    assert asyncio.run(main.find_daily_retro_story(DAY, id_="wrong-label")) is None
    assert asyncio.run(main.find_existing_retro_story(DAY, "retro", STORY_ID)) == story
    assert asyncio.run(main.find_daily_retro_story(DAY, app="unknown")) is None


def test_find_daily_retro_story_returns_none_when_absent(mock_clio):
    assert asyncio.run(main.find_daily_retro_story(DAY)) is None


@pytest.mark.parametrize(
    "labels",
    ["retro:daily", *[[{key: "retro:daily"}] for key in ("name", "label", "value")]],
)
def test_find_daily_retro_story_accepts_clio_label_shapes(mock_clio, labels):
    story = {"app": "retro", "id": STORY_ID, "title": TITLE, "labels": labels}
    mock_clio.store[("retro", STORY_ID)] = story

    assert asyncio.run(main.find_daily_retro_story(DAY)) == story


def test_find_daily_retro_story_is_fail_soft(caplog):
    with (
        caplog.at_level(logging.ERROR, logger="main"),
        patch.object(
            main.clio_client,
            "query_items",
            new=AsyncMock(side_effect=RuntimeError("clio down")),
        ),
    ):
        assert asyncio.run(main.find_daily_retro_story(DAY)) is None

    assert (
        "main",
        logging.ERROR,
        "failed to query daily retro story from Clio KV: clio down",
    ) in (caplog.record_tuples)


def test_find_daily_retro_story_ignores_non_list_response():
    with patch.object(
        main.clio_client, "query_items", new=AsyncMock(return_value={"bad": "shape"})
    ):
        assert asyncio.run(main.find_daily_retro_story(DAY)) is None


def test_find_daily_retro_story_skips_non_dict_entries():
    story = {"title": TITLE, "labels": ("retro:daily",)}
    with patch.object(
        main.clio_client, "query_items", new=AsyncMock(return_value=[None, story])
    ):
        assert asyncio.run(main.find_daily_retro_story(DAY)) == story


def test_daily_retro_rerun_updates_existing_story_idempotently_without_duplicate_create(
    monkeypatch,
):
    day = date.today().isoformat()
    title = f"Retro — {day}"
    existing = {
        "id": "retro-existing",
        "title": title,
        "labels": [main.RETRO_LABEL],
        "description": "old desc",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
        "extra": "kept",
    }
    with (
        patch.object(
            main.clio_client, "query_items", new=AsyncMock(return_value=[existing])
        ) as q,
        patch.object(
            main.clio_client, "put_item", new=AsyncMock(return_value=existing)
        ) as p,
        patch.object(
            main.clio_client, "add_comment", new=AsyncMock(return_value={})
        ) as c,
        patch.object(main.logger, "info") as info,
    ):
        result = asyncio.run(main.daily_retro(description="new desc"))

    assert result["action"] == "updated"
    assert result["id"] == "retro-existing"
    assert result["title"] == title
    assert result["description"] == "new desc"
    assert result["updated_at"] != existing["updated_at"]
    q.assert_awaited_once_with(main.RETRO_APP)
    p.assert_awaited_once()
    args, kwargs = p.await_args
    assert args == (main.RETRO_APP, "retro-existing")
    assert kwargs["description"] == "new desc"
    assert kwargs["updated_at"] == result["updated_at"]
    assert kwargs["created_at"] == existing["created_at"]
    assert kwargs["title"] == title
    assert kwargs["extra"] == "kept"
    assert "id" not in kwargs and "app" not in kwargs
    c.assert_awaited_once()
    cargs, ckwargs = c.await_args
    assert cargs == (main.RETRO_APP, "retro-existing", f"Retro updated for {day}")
    assert not ckwargs
    info.assert_called_with("updated daily retro story %s for %s", "retro-existing", day)


def test_daily_retro_comment_failure_is_fail_soft_in_unit_path():
    day = date.today().isoformat()
    existing = {
        "id": "retro-existing",
        "title": f"Retro — {day}",
        "labels": [main.RETRO_LABEL],
    }
    with (
        patch.object(
            main.clio_client, "query_items", new=AsyncMock(return_value=[existing])
        ),
        patch.object(
            main.clio_client, "put_item", new=AsyncMock(return_value=existing)
        ),
        patch.object(
            main.clio_client,
            "add_comment",
            new=AsyncMock(side_effect=RuntimeError("comment down")),
        ),
        patch.object(main.logger, "error") as error,
    ):
        result = asyncio.run(main.daily_retro(description="new desc"))

    assert result["action"] == "updated"
    assert result["id"] == "retro-existing"
    error.assert_called_once()
    message, identifier, exc = error.call_args.args
    assert message == "retro story comment failed for %s: %s"
    assert (identifier, str(exc)) == ("retro-existing", "comment down")
