"""Validation shared by the QA evidence writers."""

from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, computed_field, model_validator

COVERAGE_THRESHOLD_PERCENT = 70.0


def build_coverage_summary(
    module_percentages: Iterable[tuple[str, int | float]] | Mapping[str, int | float],
    threshold: float = COVERAGE_THRESHOLD_PERCENT,
) -> dict[str, Any]:
    """Build a PASS/FAIL coverage summary independent of tally_qa_results.

    Accept an iterable of (module_name, measured_line_coverage_percent) pairs
    or a mapping of module names to percentages. A module passes at or above
    the threshold (70.0 by default, so exactly 70 passes) and fails below it.
    Every module record includes its numeric percentage, and below-threshold
    modules are explicitly listed by name and measured percentage.
    """
    threshold = float(threshold)
    pairs = (
        module_percentages.items()
        if isinstance(module_percentages, Mapping)
        else module_percentages
    )
    modules = []
    passed_modules = []
    failed_modules = []
    below_threshold = []
    for module, percent in pairs:
        if not isinstance(module, str) or not module:
            raise ValueError("module name must be a non-empty string")
        if isinstance(percent, bool) or not isinstance(percent, (int, float)):
            raise ValueError(f"{module!r} coverage percentage must be an int or float")

        percentage = float(percent)
        passed = percentage >= threshold
        measurement = {
            "module": module,
            "percentage": percentage,
            "line_coverage_percent": percentage,
        }
        modules.append(
            {**measurement, "passed": passed, "status": "PASS" if passed else "FAIL"}
        )
        (passed_modules if passed else failed_modules).append(module)
        if percentage < threshold:
            below_threshold.append(
                {**measurement, "text": f"{module}: {percentage:g}%"}
            )

    all_passed = not failed_modules
    return {
        "threshold": threshold,
        "threshold_percent": threshold,
        "modules": modules,
        "passed": passed_modules,
        "failed": failed_modules,
        "pass_count": len(passed_modules),
        "fail_count": len(failed_modules),
        "overall_status": "PASS" if all_passed else "FAIL",
        "all_passed": all_passed,
        "below_threshold": below_threshold,
        "below_threshold_text": [record["text"] for record in below_threshold],
        "below_threshold_modules": [record["module"] for record in below_threshold],
        "below_threshold_count": len(below_threshold),
    }


summarize_coverage = build_coverage_summary
coverage_summary = build_coverage_summary
summarize_module_coverage = build_coverage_summary


def is_http_url(value: str) -> bool:
    if any(char.isspace() for char in value):
        return False
    try:
        url = urlparse(value)
        port = url.port
    except ValueError:
        return False
    return (
        url.scheme in {"http", "https"}
        and bool(url.hostname)
        and not url.netloc.endswith(":")
        and port != 0
    )


def tally_qa_results(results) -> tuple[int, int]:
    """Return (passed, failed) counts for persisted QA result records.

    Only explicit ``status == "pass"`` or ``"fail"`` values are counted
    (also accepting a ``qa_verdict`` field); records with missing or
    unrecognized statuses are ignored.
    """
    passed = 0
    failed = 0
    for record in results or []:
        if isinstance(record, dict):
            status = record.get("status", record.get("qa_verdict"))
        else:
            status = getattr(record, "status", getattr(record, "qa_verdict", None))
        if not isinstance(status, str):
            continue
        normalized = status.strip().lower()
        if normalized == "pass":
            passed += 1
        elif normalized == "fail":
            failed += 1
    return passed, failed


tally_qa_pass_fail = tally_qa_results
count_qa_results = tally_qa_results


def evidence_present(evidence_url) -> bool:
    """Return True only when the persisted evidence URL passes is_http_url."""
    return isinstance(evidence_url, str) and is_http_url(evidence_url)


derive_evidence_present = evidence_present


def _non_empty_str(value):
    return isinstance(value, str) and bool(value.strip())


def reviewer_present(record=None, *, reviewer_id=None, reviewer_name=None):
    """Return True when a persisted reviewer identifier or name field is a non-empty string."""
    if reviewer_id is not None or reviewer_name is not None:
        return _non_empty_str(reviewer_id) or _non_empty_str(reviewer_name)
    if isinstance(record, str):
        return _non_empty_str(record)
    fields = ("reviewer_id", "reviewer_name", "reviewer", "reviewer_identifier", "qa_reviewer")
    if isinstance(record, dict):
        values = [record.get(f) for f in fields]
    else:
        values = [getattr(record, f, None) for f in fields]
    return any(_non_empty_str(v) for v in values)


class QAResult(BaseModel):
    """Persisted QA result with derived reviewer/evidence flags."""

    model_config = ConfigDict(extra="allow")

    identifier: str | None = None
    status: str | None = None
    qa_verdict: str | None = None
    reviewer: str | None = None
    reviewer_id: str | None = None
    reviewer_name: str | None = None
    qa_reviewer: str | None = None
    evidence: str | None = None
    evidence_url: str | None = None
    evidence_present: bool = False

    @computed_field
    @property
    def reviewer_present(self) -> bool:
        return reviewer_present(self)

    @model_validator(mode="before")
    @classmethod
    def _coerce_evidence_url(cls, data):
        if isinstance(data, dict) and not data.get("evidence_url"):
            for key in ("evidence", "qa_evidence", "url"):
                value = data.get(key)
                if value:
                    return {**data, "evidence_url": value}
        return data

    @model_validator(mode="after")
    def _derive_evidence_present(self):
        self.evidence_present = evidence_present(self.evidence_url)
        return self


QAResultRecord = QAResult
QAReviewResult = QAResult
reviewer_present_flag = reviewer_present
