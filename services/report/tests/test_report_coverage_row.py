import re
import subprocess
import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"

_MEASURE_SCRIPT = """\
import coverage, io, os, sys

src = sys.argv[1]
sys.path.insert(0, src)
os.chdir(src)

cov = coverage.Coverage()
cov.start()
try:
    import duration_stats
finally:
    cov.stop()

buf = io.StringIO()
cov.report(morfs=[os.path.join(src, 'duration_stats.py')], file=buf, show_missing=True)
print(buf.getvalue())
"""


def _term_missing_output() -> str:
    result = subprocess.run(
        [sys.executable, "-c", _MEASURE_SCRIPT, str(SRC_DIR)],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def test_term_missing_lists_standalone_duration_stats_row_with_numeric_percentage():
    output = _term_missing_output()
    match = re.search(r"^duration_stats\.py\s+\d+\s+\d+\s+(\d+)%", output, re.MULTILINE)
    assert match is not None, output
    pct = int(match.group(1))
    assert 0 <= pct <= 100, output
