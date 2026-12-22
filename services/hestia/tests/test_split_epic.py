import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import grooming
import httpx
import issue_client
import po
import pytest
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
            "get_backlog",
            "get_analysis",
            "analyze_story",
            "plan_split",
        )
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(grooming, name, mock)
    mocks["get_analysis"].return_value = analysis(code_inspected=True)
    mocks["add_label"] = AsyncMock()
    monkeypatch.setattr(issue_client, "add_label", mocks["add_label"])
    return SimpleNamespace(**mocks)


def test_split_creates_todo_children_and_keeps_parent_as_main_story(
    upstream: SimpleNamespace,
) -> None:
    parent = story("P", "Grooming", priority=2)
    upstream.create_issue.side_effect = [{"identifier": "A"}, {"identifier": "B"}]

    result = asyncio.run(
        grooming.split_story(
            parent,
            [
                child(
                    "First",
                    description=" First scope ",
                    acceptance_criteria=[" First check ", "", None, "Second check"],
                ),
                child("Too many files", files=4),
                child("Second", files=3),
            ],
        )
    )

    first, second = [entry.args for entry in upstream.create_issue.await_args_list]
    assert first == (
        "First",
        "First scope\n\n## Acceptance criteria\n- First check\n- Second check\n\n"
        f"{grooming.DEFAULT_TEST_PLAN}",
        2,
        "P",
        ["profile:completeautomate"],
    )
    assert second[0] == "Second"
    assert second[2:] == (2, "P", ["profile:completeautomate"])
    assert second[1].startswith("## Acceptance criteria\n- Implement")
    assert "Second" in second[1]
    assert "focused test" in second[1]
    assert "effort S and within 3 affected files" in second[1]
    assert upstream.update_state.await_args_list == [
        call("A", "Todo"),
        call("B", "Todo"),
    ]
    upstream.add_label.assert_not_awaited()
    assert result == {
        "identifier": "P",
        "created": ["A", "B"],
        "rejected": ["Too many files"],
        "archived": False,
        "main_story": True,
        "skipped": False,
    }

    backlog = [
        parent,
        *(
            story(identifier, title=spec[0], parent=spec[3])
            for identifier, spec in zip(result["created"], (first, second))
        ),
    ]
    grouped = po.group_backlog(backlog)
    assert grouped["epics"] == [
        {"identifier": "P", "title": parent["title"], "stories": ["A", "B"]}
    ]
    assert grouped["orphans"] == []
    workstream = po.main_story_workstream(backlog)
    [main_story] = workstream["main_stories"]
    assert main_story["identifier"] == "P"
    assert [(item["identifier"], item["state"]) for item in main_story["children"]] == [
        ("A", "Todo"),
        ("B", "Todo"),
    ]
    assert workstream["orphans"] == []


@pytest.mark.parametrize(
    ("criteria", "expected"),
    [
        ((" Checked. ", ""), "- Checked."),
        (" Checked. ", "Checked."),
        ("## Acceptance criteria\nChecked.", "Checked."),
        ([], "- Implement the scoped change: Small."),
        ({}, "- Implement the scoped change: Small."),
    ],
)
def test_child_description_normalizes_criteria(criteria, expected):
    description = grooming.child_description(
        child("Small", acceptance_criteria=criteria)
    )
    assert description.count("## Acceptance criteria") == 1
    assert description.startswith(f"## Acceptance criteria\n{expected}")


def test_child_description_preserves_existing_criteria_and_other_sections():
    description = grooming.child_description(
        child(
            "Small",
            description=(
                "Scope\n\n## Acceptance criteria\n- Existing check\n\n"
                "## Notes\nA note.\n\n## Acceptance criteria\n"
            ),
        )
    )
    assert description == (
        "Scope\n\n## Notes\nA note.\n\n## Acceptance criteria\n- Existing check\n\n"
        f"{grooming.DEFAULT_TEST_PLAN}"
    )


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
        "main_story": True,
        "skipped": True,
        "reason": "already split",
    }
    upstream.create_issue.assert_not_called()
    upstream.update_state.assert_not_called()
    upstream.add_label.assert_not_called()


def test_split_skips_parent_with_existing_children(upstream):
    result = asyncio.run(
        grooming.split_story(story("P", "Grooming"), [child("Small")], ["A"])
    )
    assert result == {
        "identifier": "P",
        "created": [],
        "rejected": [],
        "archived": False,
        "main_story": True,
        "skipped": True,
        "reason": "already has children",
        "existing_children": ["A"],
    }
    upstream.create_issue.assert_not_awaited()
    upstream.update_state.assert_not_awaited()
    upstream.add_label.assert_not_awaited()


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
        "main_story": False,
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
    split_store,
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
    first_analysis, failing_analysis, last_analysis = (
        analysis("M"),
        analysis("L"),
        analysis(),
    )
    upstream.get_analysis.side_effect = [
        first_analysis,
        failing_analysis,
        last_analysis,
    ]
    first_plan, failing_plan = [child("Small")], [child("Other")]
    upstream.plan_split.side_effect = [first_plan, failing_plan, []]
    first_result = {"identifier": "A", "created": ["A-1"], "main_story": True}
    last_result = {"identifier": "C", "created": [], "main_story": False}
    split_story = AsyncMock(
        side_effect=[first_result, UpstreamError("store down"), last_result]
    )
    monkeypatch.setattr(grooming, "split_story", split_story)

    result = asyncio.run(grooming.run_split_pass())

    assert upstream.get_backlog.await_count == 7
    assert upstream.get_analysis.await_args_list == [call(i) for i in "ABC"]
    assert upstream.plan_split.await_args_list == [
        call(first, first_analysis),
        call(failing, failing_analysis),
        call(last, last_analysis),
    ]
    assert [entry.args for entry in split_story.await_args_list] == [
        (first, first_plan),
        (failing, failing_plan),
        (last, []),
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


def test_split_pass_skips_grooming_story_without_analysis(
    upstream, monkeypatch, split_store
):
    parent = story("P", "Grooming")
    upstream.get_backlog.return_value = [parent]
    upstream.get_analysis.return_value = None
    generate_text = AsyncMock()
    split_story = AsyncMock()
    monkeypatch.setattr(grooming, "generate_text", generate_text)
    monkeypatch.setattr(grooming, "split_story", split_story)

    result = asyncio.run(grooming.run_split_pass(backlog=[parent]))

    assert result["total"] == 1
    assert result["split"] == 0
    [outcome] = result["results"]
    assert outcome["identifier"] == "P"
    assert outcome["skipped"] is True
    assert outcome["created"] == []
    assert "analysis unavailable" in outcome["reason"]
    upstream.get_analysis.assert_awaited_once_with("P")
    upstream.plan_split.assert_not_awaited()
    upstream.create_issue.assert_not_awaited()
    generate_text.assert_not_awaited()
    split_story.assert_not_awaited()


def test_split_pass_rerun_skips_parent_without_planning_again(
    upstream, monkeypatch, split_store
):
    parent = story("P", "Grooming", parent="P")
    backlog = [parent]

    async def create(title, description, priority, parent_id, labels=None):
        identifier = title
        backlog.append(story(identifier, parent=parent_id, description=description))
        return {"identifier": identifier}

    upstream.create_issue.side_effect = create
    upstream.get_backlog.side_effect = lambda: list(backlog)
    upstream.get_analysis.return_value = analysis("M")
    upstream.plan_split.return_value = [child("B"), child("A")]
    split_story = AsyncMock(wraps=grooming.split_story)
    monkeypatch.setattr(grooming, "split_story", split_story)

    first = asyncio.run(grooming.run_split_pass(backlog=list(backlog)))
    assert upstream.get_backlog.await_count == 2
    assert first["split"] == 1
    assert first["results"][0]["created"] == ["B", "A"]

    assert asyncio.run(grooming.run_split_pass()) == {
        "total": 1,
        "split": 0,
        "results": [
            {
                "identifier": "P",
                "created": [],
                "rejected": [],
                "archived": False,
                "main_story": True,
                "skipped": True,
                "reason": "already has children",
                "existing_children": ["A", "B"],
            }
        ],
    }
    upstream.plan_split.assert_awaited_once_with(parent, analysis("M"))
    split_story.assert_awaited_once()
    assert upstream.create_issue.await_count == 2

    backlog[:] = [parent, story("B", parent="OTHER")]
    upstream.plan_split.return_value = [child("C")]
    assert asyncio.run(grooming.run_split_pass())["results"][0]["created"] == ["C"]
    assert upstream.plan_split.await_count == 2


@pytest.mark.parametrize("failure", ["create", "state"])
def test_split_serializes_and_resumes_partial_plan(upstream, split_store, failure):
    parent = story("P", "Grooming")
    backlog = {"P": parent}
    upstream.get_backlog.side_effect = lambda: [
        item.copy() for item in backlog.values()
    ]
    upstream.get_analysis.return_value = analysis()

    async def run():
        planning, release = asyncio.Event(), asyncio.Event()
        failed = False

        async def plan(*args):
            planning.set()
            await release.wait()
            return [child("A"), child("B")]

        async def create(title, description, priority, parent_id, labels=None):
            nonlocal failed
            if title == "B" and failure == "create" and not failed:
                failed = True
                raise UpstreamError("create failed")
            assert title not in backlog
            backlog[title] = story(
                title, "Backlog", title=title, description=description, parent=parent_id
            )
            return {"identifier": title}

        async def move(identifier, state):
            nonlocal failed
            if identifier == "A" and failure == "state" and not failed:
                failed = True
                raise UpstreamError("state failed")
            backlog[identifier]["state"] = state

        upstream.plan_split.side_effect = plan
        upstream.create_issue.side_effect = create
        upstream.update_state.side_effect = move
        first = asyncio.create_task(grooming.run_split_pass())
        await asyncio.wait_for(planning.wait(), timeout=1)
        overlap = await grooming.run_split_pass([parent])
        assert overlap["results"][0]["reason"] == "split in progress"
        release.set()
        assert (await first)["results"][0]["error"] == f"{failure} failed"
        assert (await grooming.run_split_pass())["split"] == 1
        assert all(backlog[child_id]["state"] == "Todo" for child_id in ("A", "B"))
        upstream.plan_split.assert_awaited_once()

    asyncio.run(run())


def test_split_retries_incomplete_inspection_without_recreating_child(
    upstream, split_store
):
    parent = story("P", "Grooming")
    upstream.get_backlog.return_value = [parent]
    upstream.plan_split.return_value = [child("A")]
    upstream.create_issue.return_value = {"identifier": "A"}
    incomplete = analysis(code_inspected=False)
    upstream.get_analysis.side_effect = [analysis("M"), None, incomplete]
    upstream.analyze_story.side_effect = [incomplete, analysis(code_inspected=True)]

    first = asyncio.run(grooming.run_split_pass([parent]))
    assert "inspection incomplete" in first["results"][0]["error"]
    upstream.update_state.assert_not_awaited()
    assert "prepared" not in split_store[("grooming-split", "P")]
    assert asyncio.run(grooming.run_split_pass([parent]))["split"] == 1
    upstream.create_issue.assert_awaited_once()
    upstream.update_state.assert_awaited_once_with("A", "Todo")


def test_split_skips_children_created_during_planning(upstream, split_store):
    parent = story("P", "Grooming")
    upstream.get_backlog.side_effect = [[parent], [parent, story("A", parent="P")]]
    upstream.plan_split.return_value = [child("B")]
    result = asyncio.run(grooming.run_split_pass([parent]))
    assert result["results"][0]["existing_children"] == ["A"]
    upstream.create_issue.assert_not_awaited()


def test_split_recovers_lost_acquisition_and_abandoned_release(
    upstream, split_store, monkeypatch
):
    parent = story("P", "Grooming")
    upstream.plan_split.return_value = [child("A")]
    backlog = [parent]
    upstream.get_backlog.side_effect = lambda: list(backlog)

    async def create(title, description, priority, parent_id, labels=None):
        backlog.append(story("A", parent=parent_id, description=description))
        return {"identifier": "A"}

    upstream.create_issue.side_effect = create
    update = grooming.update_item_fields
    lost_reply = True
    fail_release = True

    async def flaky(*args, **kwargs):
        nonlocal lost_reply
        if kwargs.get("remove_fields") and fail_release:
            raise UpstreamError("release unavailable")
        result = await update(*args, **kwargs)
        if lost_reply:
            lost_reply = False
            raise UpstreamError("acquisition reply lost")
        return result

    monkeypatch.setattr(grooming, "update_item_fields", flaky)
    assert asyncio.run(grooming.run_split_pass([parent]))["split"] == 1
    progress = split_store[("grooming-split", "P")]
    assert progress["split_owner"]
    progress["split_owner_expires_at"] = 0
    fail_release = False
    retry = asyncio.run(grooming.run_split_pass([parent]))
    assert retry["results"][0]["existing_children"] == ["A"]
    assert "split_owner" not in progress
    upstream.create_issue.assert_awaited_once()


def test_manual_child_creation_honors_split_claim(upstream, split_store, monkeypatch):
    monkeypatch.setattr(po, "review_and_refine_story", AsyncMock(return_value={}))
    create = AsyncMock()
    monkeypatch.setattr(po, "create_issue", create)

    async def run():
        async with grooming.claim_split_parent("P"):
            with pytest.raises(UpstreamError, match="split in progress"):
                await po.create_story("Child", parent_id="P")

    asyncio.run(run())
    create.assert_not_awaited()


class _BlankError(Exception):
    def __str__(self) -> str:
        return ""


def test_fail_detail_names_blank_exception_and_httpx_request():
    assert grooming._fail_detail(_BlankError()) == "_BlankError"
    request = httpx.Request("GET", "http://mnemosyne:8000/api/v1/issues/COM-1")
    timeout = httpx.ReadTimeout("", request=request)
    assert grooming._fail_detail(timeout) == (
        "ReadTimeout calling http://mnemosyne:8000/api/v1/issues/COM-1"
    )
    assert grooming._fail_detail(UpstreamError("store down")) == "store down"


def test_split_pass_names_blank_exception(monkeypatch, caplog):
    parent = story("B", "Grooming")
    monkeypatch.setattr(
        grooming, "_split_with_claim", AsyncMock(side_effect=_BlankError())
    )

    result = asyncio.run(grooming.run_split_pass(backlog=[parent]))

    assert result["results"][0]["error"] == "_BlankError"
    assert "split: story B failed: _BlankError" in caplog.text
