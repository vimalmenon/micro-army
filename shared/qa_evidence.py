"""Validation shared by the QA evidence writers."""

from urllib.parse import urlparse

from pydantic import BaseModel, model_validator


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


class QAResult(BaseModel):
    """Persisted QA result with derived reviewer/evidence flags."""

    status: str | None = None
    reviewer: str | None = None
    evidence_url: str | None = None
    evidence_present: bool = False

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
