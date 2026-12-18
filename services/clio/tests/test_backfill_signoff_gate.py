import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import backfill_story_structure as backfill
import pytest


def _write_signoff(tmp_path, content: str) -> Path:
    path = tmp_path / "story-structure.md"
    path.write_text(content, encoding="utf-8")
    return path


def test_wiki_story_structure_contains_po_and_oracle_signoff_template():
    wiki = Path(__file__).resolve().parents[3] / "wiki" / "story-structure.md"
    text = wiki.read_text(encoding="utf-8")

    assert "## Sign-off" in text
    section = text.split("## Sign-off", 1)[1].split("## Related", 1)[0]
    assert "- PO:" in section
    assert "- Oracle:" in section
    assert "_pending_" in section
    assert set(backfill.check_signoff(wiki)) == {"PO", "Oracle"}


def test_missing_signoff_markers_abort_apply_before_reading_stories(tmp_path):
    wiki = _write_signoff(tmp_path, "# Story structure\n\nNo sign-off here.\n")
    fetch = AsyncMock()

    with patch.object(backfill, "fetch_stories", new=fetch):
        with pytest.raises(
            backfill.SignoffRequiredError,
            match="recorded PO and Oracle sign-off in wiki/story-structure.md",
        ) as exc:
            asyncio.run(backfill.run_backfill(apply=True, signoff_path=wiki))

    assert "missing sign-off: PO, Oracle" in str(exc.value)
    fetch.assert_not_awaited()


def test_partial_signoff_aborts_with_missing_role(tmp_path):
    wiki = _write_signoff(
        tmp_path,
        "## Sign-off\n\n- PO: Elara — Approved 2026-12-18\n- Oracle: _pending_\n",
    )

    assert backfill.check_signoff(wiki) == ["Oracle"]
    with pytest.raises(backfill.SignoffRequiredError, match="missing sign-off: Oracle"):
        asyncio.run(backfill.run_backfill(apply=True, signoff_path=wiki))


def test_recorded_po_and_oracle_signoff_allows_apply(tmp_path):
    wiki = _write_signoff(
        tmp_path,
        "## Sign-off\n\n- PO: Elara — Approved 2026-12-18\n"
        "- Oracle: Approved 2026-12-18\n",
    )
    fetch = AsyncMock(return_value=[])

    assert backfill.check_signoff(wiki) == []
    with patch.object(backfill, "fetch_stories", new=fetch):
        result = asyncio.run(
            backfill.run_backfill(
                apply=True, signoff_path=wiki, wiki_path=tmp_path / "wiki.md"
            )
        )

    fetch.assert_awaited_once()
    assert result["writes"] == 0


def test_dry_run_does_not_require_signoff(tmp_path):
    wiki = _write_signoff(tmp_path, "# No sign-off\n")
    fetch = AsyncMock(return_value=[])

    with patch.object(backfill, "fetch_stories", new=fetch):
        result = asyncio.run(
            backfill.run_backfill(
                apply=False, signoff_path=wiki, wiki_path=tmp_path / "wiki.md"
            )
        )

    fetch.assert_awaited_once()
    assert result["writes"] == 0


def test_cli_apply_aborts_with_clear_error_when_signoff_missing(
    tmp_path, monkeypatch, capsys
):
    wiki = _write_signoff(tmp_path, "# No sign-off\n")
    monkeypatch.setattr(backfill, "SIGNOFF_PATH", wiki)

    with pytest.raises(SystemExit) as exc:
        backfill.main(["--apply"])

    captured = capsys.readouterr()
    assert exc.value.code == 1
    assert "Error:" in captured.err
    assert "PO and Oracle sign-off" in captured.err
    assert "wiki/story-structure.md" in captured.err


def test_cli_apply_missing_signoff_exits_before_any_store_write(
    tmp_path, monkeypatch, capsys
):
    wiki = _write_signoff(tmp_path, "# No sign-off\n")
    monkeypatch.setattr(backfill, "SIGNOFF_PATH", wiki)
    monkeypatch.delenv("BACKFILL_SIGNOFF", raising=False)
    fetch = AsyncMock()
    put_item = AsyncMock()

    with (
        patch.object(backfill, "fetch_stories", new=fetch),
        patch.object(backfill, "put_item", new=put_item),
        pytest.raises(SystemExit),
    ):
        backfill.main(["--apply"])

    fetch.assert_not_awaited()
    put_item.assert_not_awaited()
    assert "PO and Oracle sign-off" in capsys.readouterr().err


def test_env_signoff_allows_apply_without_file_record(tmp_path, monkeypatch):
    wiki = _write_signoff(tmp_path, "# No sign-off\n")
    monkeypatch.setenv("BACKFILL_SIGNOFF", "PO: Elara; Oracle: Approved 2026-12-18")
    fetch = AsyncMock(return_value=[])

    assert backfill.check_signoff(wiki) == []
    with patch.object(backfill, "fetch_stories", new=fetch):
        result = asyncio.run(
            backfill.run_backfill(
                apply=True, signoff_path=wiki, wiki_path=tmp_path / "wiki.md"
            )
        )

    fetch.assert_awaited_once()
    assert result["writes"] == 0
