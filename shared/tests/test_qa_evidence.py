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


def test_evidence_present_true_for_valid_http_url():
    from qa_evidence import QAResult, evidence_present

    url = "https://github.com/vimalmenon/micro-army/pull/1"
    assert evidence_present(url) is True
    result = QAResult(status="pass", evidence_url=url)
    assert result.evidence_present is True
    assert result.model_dump()["evidence_present"] is True


def test_evidence_present_false_for_invalid_url():
    from qa_evidence import QAResult, evidence_present

    for invalid in ("not-a-url", "ftp://example.com/x", "https://example.com/a b", " "):
        assert evidence_present(invalid) is False
        assert QAResult(status="pass", evidence_url=invalid).evidence_present is False


def test_evidence_present_false_for_missing_or_none():
    from qa_evidence import QAResult, evidence_present

    assert evidence_present(None) is False
    assert evidence_present("") is False
    assert evidence_present(123) is False
    assert QAResult(status="pass").evidence_present is False
    assert QAResult(status="pass", evidence_url=None).evidence_present is False
    assert QAResult(status="pass", evidence="").evidence_present is False


def test_reviewer_present_true_for_non_empty_strings():
    from qa_evidence import QAResult, reviewer_present

    assert reviewer_present(reviewer_id="reviewer-1") is True
    assert reviewer_present(reviewer_name="Maya") is True
    for record in (
        {"reviewer": "elara"},
        {"qa_reviewer": "elara"},
        {"reviewer_identifier": "id-1"},
        "elara",
        QAResult(reviewer="elara"),
        QAResult(reviewer_id="id-1"),
        QAResult(reviewer_name="Maya"),
        QAResult(reviewer_identifier="id-1"),
    ):
        assert reviewer_present(record) is True


def test_reviewer_present_false_for_missing_none_and_whitespace():
    from qa_evidence import QAResult, reviewer_present

    for record in (None, "", "   ", {}, {"reviewer": None}, {"reviewer": 123}, object(), QAResult()):
        assert reviewer_present(record) is False
    assert QAResult(reviewer="   ").reviewer_present is False
    assert QAResult(reviewer_id=None, reviewer_name="").reviewer_present is False
    assert reviewer_present("elara", reviewer_id=" ") is False


def test_qa_result_reviewer_present_field_snake_case_and_serialized():
    from qa_evidence import QAResult

    assert "reviewer_present" in QAResult.model_fields or "reviewer_present" in QAResult.model_computed_fields
    result = QAResult(identifier="COM-1", reviewer_name="Maya")
    assert result.reviewer_present is True
    assert result.model_dump()["reviewer_present"] is True
    assert result.model_dump()["reviewer_name"] == "Maya"
    assert isinstance(result.reviewer_present, bool)
