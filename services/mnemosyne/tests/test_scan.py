import subprocess
import sys
from pathlib import Path

import pytest

from scan import ScanResult, should_skip


def test_scan_result_defaults():
    fields = ScanResult().model_dump()
    assert fields == {"scanned": 0, "skipped": 0, "updated": 0}
    assert all(type(value) is int for value in fields.values())


def test_should_skip_issue_with_profile_label():
    assert should_skip({"labels": ["Backend", "profile:admin"]}) is True


@pytest.mark.parametrize(
    "issue",
    [
        {"labels": ["Backend", "profile", "not-profile:admin"]},
        {"labels": []},
        {"labels": None},
        {},
        {"labels": 42},
    ],
)
def test_should_not_skip_issue_without_profile_label(issue):
    assert should_skip(issue) is False


def test_scan_imports_cleanly():
    src = Path(__file__).resolve().parents[1] / "src"
    subprocess.run([sys.executable, "-B", "-c", "import scan"], cwd=src, check=True)
