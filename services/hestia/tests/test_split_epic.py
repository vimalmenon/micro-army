import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest

import grooming
from athena_client import UpstreamError


def analysis(effort: str = "S", files: int = 0, **extra: object) -> dict:
    return {"effort": effort, "affected_files": ["file"] * files, **extra}


def story(identifier: str, state: str = "Todo", **extra: object) -> dict:
    return {
        "identifier": identifier,
        "state": state,
        "title": f"Story {identifier}",
        **extra,
    }


def child(title: str, effort: str = "S", files: int = 1, **extra: object) -> dict:
    return {
        "title": title,
        "description": "",
        "effort": effort,
        "affected_files": ["file"] * files,
        **extra,
    }


@pytest.fixture
def upstream(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    mocks = {
        name: AsyncMock()
        for name in (
            "create_issue",
            "update_state",
            "add_label",
            "get_backlog",
            "get_analysis",
            "plan_split",
        )
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(grooming, name, mock)
    return SimpleNamespace(**mocks)


def test_split_creates_todo_children_and_archives_and_labels_parent(
    upstream: SimpleNamespace,
) -> None:
    parent = story("P", "Grooming", priority=2)
    upstream.create_issue.side_effect = [{"identifier": "A"}, {"identifier": "B"}]

    result = asyncio.run(
        grooming.split_story(
            parent,
            [
                child("First", description="First scope"),
                child("Too many files", files=4),
                child("Second", files=3),
            ],
        )
    )

    assert upstream.create_issue.await_args_list == [
        call("First", "First scope", 2, "P"),
        call("Second", "", 2, "P"),
    ]
    assert upstream.update_state.await_args_list == [
        call("A", "Todo"),
        call("B", "Todo"),
        call("P", "Archived"),
    ]
    assert all(c.args[1] != "Ready" for c in upstream.update_state.await_args_list)
    upstream.add_label.assert_awaited_once_with("P", "split-epic")
    assert result == {
        "identifier": "P",
        "created": ["A", "B"],
        "rejected": ["Too many files"],
        "archived": True,
        "skipped": False,
    }


@pytest.mark.parametrize(
    "parent",
    [story("P", " archived "), story("P", "Grooming", labels=["split-epic"])],
)
def test_split_skips_already_split_parent(
    upstream: SimpleNamespace, parent: dict
) -> None:
    result = asyncio.run(grooming.split_story(parent, [child("Small")]))

    assert result == {
        "identifier": "P",
        "created": [],
        "rejected": [],
        "archived": False,
        "skipped": True,
        "reason": "already split",
    }
    upstream.create_issue.assert_not_called()
    upstream.update_state.assert_not_called()
    upstream.add_label.assert_not_called()


def test_split_leaves_parent_unchanged_when_all_children_are_rejected(
    upstream: SimpleNamespace,
) -> None:
    children = [child("Medium", effort="M"), child("Four files", files=4), child(" ")]
    result = asyncio.run(grooming.split_story(story("P", "Grooming"), children))

    assert result == {
        "identifier": "P",
        "created": [],
        "rejected": ["Medium", "Four files", "untitled"],
        "archived": False,
        "skipped": False,
        "reason": "no small children to create",
    }
    upstream.create_issue.assert_not_called()
    upstream.update_state.assert_not_called()
    upstream.add_label.assert_not_called()


@pytest.mark.parametrize(
    ("spec", "small"),
    [
        (child(""), False),
        (child(" \t "), False),
        (child("Medium", effort="M"), False),
        (child("Four files", files=4), False),
        (child("No files", files=0), True),
        (child(" Three files ", files=3), True),
        (None, False),
    ],
)
def test_child_smallness_and_partition(spec: dict | None, small: bool) -> None:
    assert grooming.is_small_child(spec) is small
    assert grooming.partition_children([spec]) == (
        ([spec], []) if small else ([], [spec])
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('[{"title": "Small"}]', [{"title": "Small"}]),
        (' \n```json\n[null, {"title": "Small"}]\n```\n ', [{"title": "Small"}]),
        ('```\n[{"title": "Small"}]\n```', [{"title": "Small"}]),
        ('{"title": "Not an array"}', []),
        ("garbage", []),
    ],
)
def test_parse_split_plan(raw: str, expected: list[dict]) -> None:
    assert grooming.parse_split_plan(raw) == expected


@pytest.mark.parametrize(
    ("sizing", "excerpts"),
    [
        (
            analysis("M", affected_files=["src/main.py"], notes="Separate the routes."),
            ("src/main.py", "Separate the routes."),
        ),
        (None, ("Apollo analysis is unavailable",)),
    ],
)
def test_plan_split_includes_story_and_analysis(
    monkeypatch: pytest.MonkeyPatch,
    sizing: dict | None,
    excerpts: tuple[str, ...],
) -> None:
    generate_text = AsyncMock(return_value='[{"title": "Small"}]')
    monkeypatch.setattr(grooming, "generate_text", generate_text)

    result = asyncio.run(
        grooming.plan_split(story("P", description="Parent scope"), sizing)
    )

    assert result == [{"title": "Small"}]
    generate_text.assert_awaited_once()
    prompt = generate_text.await_args.args[0]
    assert all(text in prompt for text in ("Story P", "Parent scope", *excerpts))
    assert generate_text.await_args.kwargs == {"system": grooming.SPLIT_SYSTEM_PROMPT}


def test_split_pass_filters_backlog_and_isolates_story_failures(
    upstream: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    first = story("A", " grooming ")
    failing = story("B", "Grooming")
    last = story("C", "Grooming")
    upstream.get_backlog.return_value = [
        story("T"),
        first,
        failing,
        last,
        story("R", "Ready"),
    ]
    first_analysis, failing_analysis = analysis("M"), analysis("L")
    upstream.get_analysis.side_effect = [first_analysis, failing_analysis, None]
    first_plan, failing_plan = [child("Small")], [child("Other")]
    upstream.plan_split.side_effect = [first_plan, failing_plan, []]
    first_result = {"identifier": "A", "created": ["A-1"]}
    last_result = {"identifier": "C", "created": []}
    split_story = AsyncMock(
        side_effect=[first_result, UpstreamError("store down"), last_result]
    )
    monkeypatch.setattr(grooming, "split_story", split_story)

    result = asyncio.run(grooming.run_split_pass())

    upstream.get_backlog.assert_awaited_once_with()
    assert upstream.get_analysis.await_args_list == [call(i) for i in "ABC"]
    assert upstream.plan_split.await_args_list == [
        call(first, first_analysis),
        call(failing, failing_analysis),
        call(last, None),
    ]
    assert split_story.await_args_list == [
        call(first, first_plan),
        call(failing, failing_plan),
        call(last, []),
    ]
    assert result == {
        "total": 3,
        "split": 1,
        "results": [
            first_result,
            {"identifier": "B", "error": "store down"},
            last_result,
        ],
    }
    assert "split: story B failed: store down" in caplog.text
