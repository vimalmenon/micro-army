"""Validation shared by the QA evidence writers."""

from urllib.parse import urlparse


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
