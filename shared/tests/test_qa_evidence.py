import pytest

from qa_evidence import is_http_url


@pytest.mark.parametrize(
    "value",
    [
        "http://ci.example.com/42",
        "https://ci.example.com/runs/42?x=1",
        "http://localhost:8080/evidence",
        "https://example.com",
    ],
)
def test_accepts_http_and_https_evidence_urls(value: str) -> None:
    assert is_http_url(value) is True


@pytest.mark.parametrize(
    "value",
    [
        "",
        "ftp://ci.example.com/42",
        "/runs/42",
        "https://ci.example.com/42 ",
        "https://ci.example.com/42\n",
        "https://ci.example.com:",
        "http://example.com:0/evidence",
        "http://example.com:notaport/evidence",
    ],
)
def test_rejects_invalid_evidence_urls(value: str) -> None:
    assert is_http_url(value) is False


def test_tally_qa_results_pass_only():
    from qa_evidence import tally_qa_results

    assert tally_qa_results([{"status": "pass"}, {"status": "pass"}]) == (2, 0)


def test_tally_qa_results_fail_only():
    from qa_evidence import tally_qa_results

    assert tally_qa_results([{"status": "fail"}]) == (0, 1)


def test_tally_qa_results_mixed_ignores_unknown_and_missing():
    from qa_evidence import tally_qa_results

    records = [
        {"status": "pass"},
        {"status": "fail"},
        {"status": "pass"},
        {"status": "unknown"},
        {"status": ""},
        {},
        {"qa_verdict": "fail"},
        {"status": None},
    ]
    assert tally_qa_results(records) == (2, 2)


def test_tally_qa_results_empty():
    from qa_evidence import tally_qa_results

    assert tally_qa_results([]) == (0, 0)
    assert tally_qa_results(None) == (0, 0)
