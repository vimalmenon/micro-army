from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPORT_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPORT_ROOT / "src"

_TERM_MISSING_ROW = re.compile(r"(.+?)\s+(\d+)\s+(\d+)\s+(\d+)%(?:\s+(.*))?")

_MEASURE_SCRIPT = """\
import importlib
import sys
from pathlib import Path

import coverage

src = Path(sys.argv[1])
sys.path.insert(0, str(src))
modules = sorted(src.glob("*.py"))

cov = coverage.Coverage(source=[str(src)], config_file=False)
cov.start()
try:
    for module in modules:
        importlib.import_module(module.stem)
finally:
    cov.stop()

cov.report(morfs=[str(module) for module in modules], show_missing=True)
"""


def parse_term_missing(text: str) -> dict[str, dict[str, int | str]]:
    """Parse a term-missing coverage table into rows keyed by module basename."""
    rows: dict[str, dict[str, int | str]] = {}
    for line in text.splitlines():
        match = _TERM_MISSING_ROW.fullmatch(line.strip())
        if match is None:
            continue
        name, stmts, miss, cover, missing = match.groups()
        if name == "TOTAL":
            continue
        rows[Path(name).name] = {
            "stmts": int(stmts),
            "miss": int(miss),
            "cover": int(cover),
            "missing": (missing or "").strip(),
        }
    return rows


def run_term_missing() -> str:
    """Measure imports of the report source modules and return the coverage table."""
    with tempfile.TemporaryDirectory() as tmp:
        cov_file = Path(tmp) / ".coverage"
        result = subprocess.run(
            [sys.executable, "-c", _MEASURE_SCRIPT, str(SRC_DIR)],
            cwd=str(REPORT_ROOT),
            env={**os.environ, "COVERAGE_FILE": str(cov_file)},
            capture_output=True,
            text=True,
            check=True,
        )
    return result.stdout


def term_missing_rows() -> dict[str, dict[str, int | str]]:
    """Measure report source coverage and return the parsed module rows."""
    return parse_term_missing(run_term_missing())
