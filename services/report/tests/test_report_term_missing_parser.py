from __future__ import annotations

from conftest import parse_term_missing, run_term_missing

_SAMPLE_TABLE = """\
Name                 Stmts   Miss  Cover   Missing
--------------------------------------------------
duration_stats.py       40      8    80%   10-12, 15, 20
src/main.py             20      0   100%
models.py               45      3    93%   20, 33-34

malformed.py            invalid row
--------------------------------------------------
TOTAL                  105     11    90%
"""


def test_parse_term_missing_returns_only_module_basenames() -> None:
    """Ignore headers, separators, totals, blank lines, and malformed rows."""
    assert set(parse_term_missing(_SAMPLE_TABLE)) == {
        "duration_stats.py",
        "main.py",
        "models.py",
    }


def test_parse_term_missing_preserves_fields_with_and_without_missing_lines() -> None:
    """Parse numeric fields and preserve the missing-line text when present."""
    rows = parse_term_missing(_SAMPLE_TABLE)

    assert rows["duration_stats.py"] == {
        "stmts": 40,
        "miss": 8,
        "cover": 80,
        "missing": "10-12, 15, 20",
    }
    assert rows["main.py"] == {
        "stmts": 20,
        "miss": 0,
        "cover": 100,
        "missing": "",
    }


def test_run_term_missing_produces_parseable_coverage() -> None:
    """Check that the subprocess reports numeric coverage for duration stats."""
    rows = parse_term_missing(run_term_missing())

    assert "duration_stats.py" in rows
    row = rows["duration_stats.py"]
    assert all(isinstance(row[field], int) for field in ("stmts", "miss", "cover"))
