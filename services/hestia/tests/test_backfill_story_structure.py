import asyncio
import importlib.util
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock, call

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_story_structure.py"
spec = importlib.util.spec_from_file_location(SCRIPT.stem, SCRIPT)
backfill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backfill)


def story(identifier, title="Legacy story"):
    return {"identifier": identifier, "title": title}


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
    mocks["create_issue"].return_value = {"identifier": "WRAPPER"}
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
        "linked_orphans": 0,
        "writes": 0,
        "failures": 0,
    }
    assert (
        capsys.readouterr().out
        == "Missing acceptance criteria: 2\nUnparented stories: 1\n"
    )
    mocks["story_structure_violations"].assert_awaited_once_with()
    assert_no_writes(mocks)


@pytest.mark.parametrize("reuse_wrapper", [False, True])
def test_apply_links_then_fills_specs_and_rerun_writes_nothing(
    mocks, signed, reuse_wrapper
):
    wrapper = story(" WRAPPER ", f" {backfill.WRAPPER_TITLE} ")
    a, b, x, y = (story(identifier) for identifier in (" A ", "B", "X", "Y"))
    items = [a, b, x, y] + ([wrapper] if reuse_wrapper else [])
    before = violations(
        items=items, missing=[a, b, x, y], unparented=[a, wrapper, {}, b]
    )
    linked = violations(items=items, missing=[x, y, wrapper, {}])
    clean = violations(items=items)

    async def fetch_violations():
        count = mocks["story_structure_violations"].await_count
        if count == 1:
            return before
        if count == 2:
            assert mocks["update_issue"].await_args_list == [
                call("A", parent_id="WRAPPER"),
                call("B", parent_id="WRAPPER"),
            ]
            return linked
        return clean

    mocks["story_structure_violations"].side_effect = fetch_violations
    mocks["get_item_strict"].side_effect = [{"notes": "Preserve me"}, None]
    summary = asyncio.run(backfill.run_backfill(apply=True, signoff_path=signed))

    if reuse_wrapper:
        mocks["create_issue"].assert_not_awaited()
    else:
        mocks["create_issue"].assert_awaited_once_with(
            backfill.WRAPPER_TITLE,
            backfill.WRAPPER_DESCRIPTION,
            None,
            None,
            ["profile:admin"],
        )
        assert "## Acceptance criteria\n- " in backfill.WRAPPER_DESCRIPTION
    assert summary == {
        "missing_criteria": 4,
        "unparented": 4,
        "placeholders": 2,
        "wrappers": int(not reuse_wrapper),
        "linked_orphans": 2,
        "writes": 4 + int(not reuse_wrapper),
        "failures": 0,
    }
    assert mocks["get_item_strict"].await_args_list == [
        call("po", "specs:X"),
        call("po", "specs:Y"),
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
    for name, mock in mocks.items():
        if name != "story_structure_violations":
            mock.reset_mock()
    assert (
        asyncio.run(backfill.run_backfill(apply=True, signoff_path=signed))["writes"]
        == 0
    )
    assert_no_writes(mocks)


@pytest.mark.parametrize("create_fails", [False, True])
def test_apply_logs_failures_and_continues(mocks, signed, caplog, create_fails):
    wrapper = story("WRAPPER", backfill.WRAPPER_TITLE)
    a, b, c = story("A"), story("B"), story("C")
    initial = violations(items=[] if create_fails else [wrapper], unparented=[a, b])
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
            call("A", parent_id="WRAPPER"),
            call("B", parent_id="WRAPPER"),
        ]
    assert mocks["put_item"].await_args.args == ("po", "specs:C")
    messages = [
        message
        for name, level, message in caplog.record_tuples
        if name == "backfill_story_structure" and level == 40
    ]
    assert messages == [
        (
            "failed to create wrapper: create error"
            if create_fails
            else "failed to link orphan A to wrapper WRAPPER: link error"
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
    mocks, signed, tmp_path, monkeypatch, apply
):
    audit = Mock()
    monkeypatch.setattr(backfill, "update_audit_report", audit)
    wiki = tmp_path / "audit.md"
    args = ["--update-wiki", "--wiki", str(wiki), "--signoff", str(signed)]
    assert backfill.main(args + (["--apply"] if apply else [])) == 0
    counts = {"missing_criteria": 0, "unparented": 0}
    audit.assert_called_once_with(wiki, before=counts, after=counts if apply else None)
    assert_no_writes(mocks)


def test_cli_returns_one_on_unexpected_error(mocks, caplog):
    mocks["story_structure_violations"].side_effect = RuntimeError(
        "backlog unavailable"
    )
    assert backfill.main([]) == 1
    assert "story-structure backfill failed: backlog unavailable" in caplog.text
    assert_no_writes(mocks)
