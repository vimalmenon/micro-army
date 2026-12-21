import asyncio
import importlib.util
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock, call

import pytest
from story_structure import PLACEHOLDER_ACCEPTANCE_CRITERIA_MARKER

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_story_structure.py"
spec = importlib.util.spec_from_file_location(SCRIPT.stem, SCRIPT)
backfill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backfill)


def story(identifier, title="Legacy story", **fields):
    return {"identifier": identifier, "title": title, "state": "Backlog", **fields}


def violations(*, items=(), missing=(), unparented=()):
    return {
        "total": len(items),
        "items": list(items),
        "missing_acceptance_criteria": list(missing),
        "unparented": list(unparented),
    }


@pytest.fixture
def mocks(monkeypatch, tmp_path):
    monkeypatch.delenv("BACKFILL_SIGNOFF", raising=False)
    monkeypatch.setattr(backfill, "WIKI_PATH", tmp_path / "wiki.md")
    mocks = {}
    for owner, name in (
        (backfill.po, "story_structure_violations"),
        (backfill.mnemosyne_client, "create_issue"),
        (backfill.mnemosyne_client, "update_issue"),
        (backfill, "get_item_strict"),
        (backfill, "update_item_fields"),
        (backfill, "put_item"),
    ):
        mocks[name] = AsyncMock(name=name)
        monkeypatch.setattr(owner, name, mocks[name])
    mocks["story_structure_violations"].return_value = violations()
    mocks["create_issue"].return_value = {"identifier": "BUCKET"}
    mocks["get_item_strict"].return_value = None
    return mocks


@pytest.fixture
def signed(mocks):
    path = backfill.WIKI_PATH
    path.write_text(
        "# Wiki\n\n## Sign-off\n- PO: Alex, 2026-12-20\n"
        "- Oracle: Blair, 2026-12-20\n\n## Related\n",
        encoding="utf-8",
    )
    return path


def assert_no_writes(mocks):
    for name, mock in mocks.items():
        if name != "story_structure_violations":
            mock.assert_not_awaited()


@pytest.mark.parametrize(
    "placeholder", [None, "pending", "TODO", "tbd", "required", "template", "awaiting"]
)
def test_signoff_rejects_missing_and_placeholder_entries(mocks, placeholder):
    path = backfill.WIKI_PATH
    if placeholder is not None:
        path.write_text(
            f"## Sign-off\n- PO: _{placeholder}_\n- Oracle: Approval {placeholder}\n"
            "## Unrelated\n- PO: Alex\n- Oracle: Blair\n",
            encoding="utf-8",
        )
    assert backfill.check_signoff(path) == ["PO", "Oracle"]
    with pytest.raises(backfill.SignoffRequiredError, match="PO, Oracle"):
        backfill.ensure_signoff(path)


def test_signoff_accepts_wiki_and_env(signed, monkeypatch):
    assert backfill.check_signoff(signed) == []
    signed.write_text("- PO: Alex\n- Oracle:\n", encoding="utf-8")
    assert backfill.check_signoff(signed) == ["Oracle"]
    monkeypatch.setenv("BACKFILL_SIGNOFF", "- Oracle: Blair")
    assert backfill.check_signoff(signed) == []


@pytest.mark.parametrize("separator", [";", "|"])
def test_signoff_accepts_both_env_separators(mocks, monkeypatch, separator):
    monkeypatch.setenv("BACKFILL_SIGNOFF", f"PO: Alex{separator}Oracle: Blair")
    backfill.ensure_signoff()


def test_unsigned_cli_stops_before_reads_or_writes(mocks, capsys):
    assert backfill.main(["--apply", "--update-wiki"]) == 1
    assert "missing sign-off: PO, Oracle" in capsys.readouterr().err
    mocks["story_structure_violations"].assert_not_awaited()
    assert_no_writes(mocks)
    assert not backfill.WIKI_PATH.exists()


def test_dry_run_prints_counts_without_upstream_writes(mocks, capsys):
    orphan, parent = story("A"), story("B")
    mocks["story_structure_violations"].return_value = violations(
        items=[orphan, parent], missing=[orphan, parent], unparented=[orphan]
    )
    assert asyncio.run(backfill.run_backfill()) == {
        "missing_criteria": 2,
        "unparented": 1,
        "placeholders": 0,
        "wrappers": 0,
        "buckets": 0,
        "linked_orphans": 0,
        "writes": 0,
        "failures": 0,
    }
    assert (
        capsys.readouterr().out
        == "Missing acceptance criteria: 2\nUnparented stories: 1\n"
        "Open-state eligible missing acceptance criteria: 2\n"
        "Open-state eligible unparented stories: 1\n"
    )
    mocks["story_structure_violations"].assert_awaited_once_with()
    assert_no_writes(mocks)


@pytest.mark.parametrize("reuse_bucket", [False, True])
def test_apply_links_then_fills_specs_and_rerun_writes_nothing(
    mocks, signed, reuse_bucket, capsys
):
    bucket = story("BUCKET", "Story structure backfill bucket: 2026-Q1")
    epic = story("COM-10", "Epic: Improve onboarding", labels=["epic"])
    inferred = story(" A ", labels=["epic:com-10"], state="Grooming")
    orphan = story("B", created_at="2026-01-15")
    blocked = story("C", state=" blocked ", createdAt="2026-03-31T11:00:00Z")
    terminal = [
        story(state, state=state)
        for state in ("Done", "Archived", "Canceled", "Duplicate")
    ]
    x, y = story("X", state="In Progress"), story("Y")
    description_placeholder = story(
        "Z", description=f"## Acceptance criteria\n{backfill.PLACEHOLDER}"
    )
    items = [epic, inferred, orphan, blocked, x, y, description_placeholder, *terminal]
    initial_buckets = [bucket] if reuse_bucket else []
    before = violations(
        items=items + initial_buckets,
        missing=[inferred, orphan, blocked, x, y, description_placeholder, *terminal],
        unparented=[inferred, orphan, blocked, *initial_buckets, *terminal],
    )
    linked = violations(
        items=[*items, bucket],
        missing=[x, y, description_placeholder, bucket, blocked, *terminal],
        unparented=terminal,
    )

    async def fetch_violations():
        return (
            before if mocks["story_structure_violations"].await_count == 1 else linked
        )

    mocks["story_structure_violations"].side_effect = fetch_violations
    specs = {"specs:X": {"notes": "Preserve me"}}
    mocks["get_item_strict"].side_effect = lambda app, spec_id: specs.get(spec_id)
    mocks["update_item_fields"].side_effect = lambda app, spec_id, fields: specs[
        spec_id
    ].update(fields)
    mocks["put_item"].side_effect = lambda app, spec_id, **fields: specs.update(
        {spec_id: fields}
    )
    summary = asyncio.run(backfill.run_backfill(apply=True, signoff_path=signed))

    assert mocks["update_issue"].await_args_list == [
        call("A", parent_id="COM-10"),
        call("B", parent_id="BUCKET"),
        call("C", parent_id="BUCKET"),
    ]
    if reuse_bucket:
        mocks["create_issue"].assert_not_awaited()
    else:
        mocks["create_issue"].assert_awaited_once_with(
            bucket["title"],
            backfill.BUCKET_DESCRIPTION,
            None,
            None,
            ["profile:admin"],
        )
        assert "## Acceptance criteria\n- " in backfill.BUCKET_DESCRIPTION
    assert summary == {
        "missing_criteria": 10,
        "unparented": 7 + int(reuse_bucket),
        "placeholders": 2,
        "wrappers": 0,
        "buckets": int(not reuse_bucket),
        "linked_orphans": 3,
        "writes": 5 + int(not reuse_bucket),
        "failures": 0,
    }
    assert capsys.readouterr().out.endswith(
        "Open-state eligible missing acceptance criteria: 5\n"
        "Open-state eligible unparented stories: 3\n"
    )
    assert mocks["get_item_strict"].await_args_list == [
        call("po", "specs:X"),
        call("po", "specs:Y"),
        call("po", "specs:Z"),
    ]
    fields = mocks["update_item_fields"].await_args.args[2]
    at = fields["updated_at"]
    assert datetime.fromisoformat(at).utcoffset().total_seconds() == 0
    mocks["update_item_fields"].assert_awaited_once_with(
        "po", "specs:X", {"acceptance_criteria": backfill.PLACEHOLDER, "updated_at": at}
    )
    mocks["put_item"].assert_awaited_once_with(
        "po",
        "specs:Y",
        identifier="Y",
        acceptance_criteria=backfill.PLACEHOLDER,
        created_at=at,
        updated_at=at,
    )
    assert PLACEHOLDER_ACCEPTANCE_CRITERIA_MARKER in fields["acceptance_criteria"]
    for name, mock in mocks.items():
        if name != "story_structure_violations":
            mock.reset_mock()
    second = asyncio.run(backfill.run_backfill(apply=True, signoff_path=signed))
    assert second["missing_criteria"] == len(linked["missing_acceptance_criteria"])
    assert second["writes"] == 0
    for name in ("create_issue", "update_issue", "update_item_fields", "put_item"):
        mocks[name].assert_not_awaited()


def test_is_retro_daily_story_matches_label_case_insensitively():
    assert backfill.is_retro_daily_story(story("COM-1", labels=[" ReTrO:DaIlY "]))
    assert not backfill.is_retro_daily_story(story("COM-2", labels=["profile:admin"]))


def test_apply_skips_retro_daily_but_still_links_a_normal_orphan(mocks, signed, capsys):
    retro_story = story(
        "COM-2747",
        "Retro — 2026-12-19",
        labels=["ReTrO:DaIlY"],
        created_at="2026-12-19",
    )
    normal = story("COM-800", "Normal orphan", created_at="2026-10-01")
    bucket = story("BUCKET", backfill.bucket_title("2026-Q4"))
    before = violations(
        items=[retro_story, normal],
        missing=[retro_story],
        unparented=[retro_story, normal],
    )
    after = violations(
        items=[retro_story, normal, bucket],
        missing=[],
        unparented=[retro_story],
    )
    mocks["story_structure_violations"].side_effect = [before, after]

    summary = asyncio.run(backfill.run_backfill(apply=True, signoff_path=signed))

    mocks["create_issue"].assert_awaited_once_with(
        backfill.bucket_title("2026-Q4"),
        backfill.BUCKET_DESCRIPTION,
        None,
        None,
        ["profile:admin"],
    )
    mocks["update_issue"].assert_awaited_once_with("COM-800", parent_id="BUCKET")
    assert summary["linked_orphans"] == 1
    assert summary["buckets"] == 1
    assert summary["writes"] == 2
    assert summary["placeholders"] == 0
    output = capsys.readouterr().out
    assert "Open-state eligible missing acceptance criteria: 0" in output
    assert "Open-state eligible unparented stories: 1" in output


def test_inference_uses_existing_children_and_sorts_matching_titles():
    feature = story("COM-20", "Feature: Story search")
    epic = story("COM-10", "Improve story search")
    child = story("COM-11", parent="COM-10")
    orphan = story(
        "COM-2", description="Feature: Story search and improve story search"
    )
    assert backfill.infer_parent_identifier(orphan, [feature, epic, child]) == "COM-10"


@pytest.mark.parametrize(
    "created, expected",
    [("2026-04-01", "2026-Q2"), ("2026-02-31", "undated"), (None, "undated")],
)
def test_bucket_key(created, expected):
    assert backfill.bucket_key(story("A", created_at=created)) == expected


@pytest.mark.parametrize("create_fails", [False, True])
def test_apply_logs_failures_and_continues(mocks, signed, caplog, create_fails):
    bucket = story("BUCKET", backfill.bucket_title("undated"))
    a, b, c = story("A"), story("B"), story("C")
    initial = (
        violations(unparented=[a])
        if create_fails
        else violations(items=[bucket], unparented=[a, b])
    )
    mocks["story_structure_violations"].side_effect = [
        initial,
        violations(missing=[a, b, c]),
        violations(),
    ]
    if create_fails:
        mocks["create_issue"].side_effect = RuntimeError("create error")
    else:
        mocks["update_issue"].side_effect = [RuntimeError("link error"), None]
    mocks["get_item_strict"].side_effect = [RuntimeError("read error"), None, None]
    mocks["put_item"].side_effect = [RuntimeError("put error"), None]

    summary = asyncio.run(backfill.run_backfill(apply=True, signoff_path=signed))

    assert summary["failures"] == 3
    assert summary["writes"] == (1 if create_fails else 2)
    assert summary["placeholders"] == 1
    if create_fails:
        mocks["update_issue"].assert_not_awaited()
    else:
        assert mocks["update_issue"].await_args_list == [
            call("A", parent_id="BUCKET"),
            call("B", parent_id="BUCKET"),
        ]
    assert mocks["put_item"].await_args.args == ("po", "specs:C")
    messages = [
        message
        for name, level, message in caplog.record_tuples
        if name == "backfill_story_structure" and level == 40
    ]
    assert messages == [
        (
            "failed to create bucket Story structure backfill bucket: undated: create error"
            if create_fails
            else "failed to link orphan A to parent BUCKET: link error"
        ),
        "failed to read po spec specs:A: read error",
        "failed to write placeholder to specs:B: put error",
    ]


def test_audit_report_replaces_only_its_section(tmp_path):
    wiki = tmp_path / "nested" / "wiki.md"
    backfill.update_audit_report(wiki, before={"missing_criteria": 3, "unparented": 2})
    dry = wiki.read_text(encoding="utf-8")
    assert "| Missing acceptance criteria | 3 | \u2014 |" in dry
    assert "| Unparented stories | 2 | \u2014 |" in dry
    prefix = "# Wiki\n\n## Sign-off\n- PO: Alex\n\n"
    suffix = "## Related\nSee validation.\n"
    wiki.write_text(prefix + dry + "\n" + suffix, encoding="utf-8")

    backfill.update_audit_report(
        wiki,
        before={"missing_acceptance_criteria": 3, "unparented": 2},
        after={"missing_criteria": 1, "unparented": 0},
    )
    assert wiki.read_text(encoding="utf-8") == (
        prefix + "## Backfill audit report\n\n"
        "| Metric | Before (dry-run) | After (apply) |\n"
        "| --- | --- | --- |\n"
        "| Missing acceptance criteria | 3 | 1 |\n"
        "| Unparented stories | 2 | 0 |\n\n" + suffix
    )


@pytest.mark.parametrize("apply", [False, True])
def test_cli_success_updates_wiki_when_requested(
    mocks, signed, tmp_path, monkeypatch, apply, capsys
):
    audit = Mock()
    monkeypatch.setattr(backfill, "update_audit_report", audit)
    wiki = tmp_path / "audit.md"
    args = ["--update-wiki", "--wiki", str(wiki), "--signoff", str(signed)]
    assert backfill.main(args + (["--apply"] if apply else [])) == 0
    counts = {"missing_criteria": 0, "unparented": 0}
    audit.assert_called_once_with(wiki, before=counts, after=counts if apply else None)
    assert capsys.readouterr().out == (
        "Missing acceptance criteria: 0\nUnparented stories: 0\n"
        "Open-state eligible missing acceptance criteria: 0\n"
        "Open-state eligible unparented stories: 0\n"
    )
    assert_no_writes(mocks)


def test_cli_returns_one_on_unexpected_error(mocks, caplog):
    mocks["story_structure_violations"].side_effect = RuntimeError(
        "backlog unavailable"
    )
    assert backfill.main([]) == 1
    assert "story-structure backfill failed: backlog unavailable" in caplog.text
    assert_no_writes(mocks)
