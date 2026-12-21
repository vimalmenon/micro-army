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


def test_coverage_summary_all_pass_case():
    from qa_evidence import build_coverage_summary

    pairs = [
        ("shared/qa_evidence.py", 97.0),
        ("services/report/src/models.py", 100.0),
        ("services/report/src/main.py", 82.5),
    ]
    summary = build_coverage_summary(pairs)

    assert summary["overall_status"] == "PASS"
    assert summary["all_passed"] is True
    assert summary["threshold"] == 70.0
    assert summary["threshold_percent"] == 70.0
    assert summary["passed"] == [
        "shared/qa_evidence.py",
        "services/report/src/models.py",
        "services/report/src/main.py",
    ]
    assert summary["failed"] == []
    assert summary["pass_count"] == 3
    assert summary["fail_count"] == 0
    assert summary["below_threshold"] == []
    assert summary["below_threshold_text"] == []
    assert summary["below_threshold_modules"] == []
    assert summary["below_threshold_count"] == 0
    assert [
        (record["module"], record["percentage"], record["status"])
        for record in summary["modules"]
    ] == [
        ("shared/qa_evidence.py", 97.0, "PASS"),
        ("services/report/src/models.py", 100.0, "PASS"),
        ("services/report/src/main.py", 82.5, "PASS"),
    ]


def test_coverage_summary_mixed_lists_below_threshold_module_with_percentage():
    from qa_evidence import build_coverage_summary

    summary = build_coverage_summary(
        [
            ("shared/qa_evidence.py", 96.0),
            ("services/report/src/main.py", 62.5),
        ]
    )

    assert summary["overall_status"] == "FAIL"
    assert summary["all_passed"] is False
    assert summary["passed"] == ["shared/qa_evidence.py"]
    assert summary["failed"] == ["services/report/src/main.py"]
    assert summary["pass_count"] == 1
    assert summary["fail_count"] == 1
    assert summary["below_threshold"] == [
        {
            "module": "services/report/src/main.py",
            "percentage": 62.5,
            "line_coverage_percent": 62.5,
            "text": "services/report/src/main.py: 62.5%",
        }
    ]
    assert summary["below_threshold_text"] == [
        "services/report/src/main.py: 62.5%"
    ]
    assert summary["below_threshold_modules"] == ["services/report/src/main.py"]
    assert summary["below_threshold_count"] == 1
    failing = next(
        record
        for record in summary["modules"]
        if record["module"] == "services/report/src/main.py"
    )
    assert failing["percentage"] == 62.5
    assert failing["line_coverage_percent"] == 62.5
    assert failing["status"] == "FAIL"
    assert failing["passed"] is False
    assert "services/report/src/main.py" in summary["below_threshold_text"][0]
    assert "62.5%" in summary["below_threshold_text"][0]


def test_coverage_summary_boundary_exactly_seventy_percent_passes():
    from qa_evidence import build_coverage_summary

    summary = build_coverage_summary(
        [
            ("boundary.py", 70),
            ("below.py", 69.99),
            ("above.py", 70.01),
        ]
    )

    by_module = {record["module"]: record for record in summary["modules"]}
    assert by_module["boundary.py"]["percentage"] == 70.0
    assert isinstance(by_module["boundary.py"]["percentage"], float)
    assert by_module["boundary.py"]["status"] == "PASS"
    assert by_module["boundary.py"]["passed"] is True
    assert by_module["below.py"]["status"] == "FAIL"
    assert by_module["below.py"]["passed"] is False
    assert by_module["above.py"]["status"] == "PASS"
    assert summary["passed"] == ["boundary.py", "above.py"]
    assert summary["failed"] == ["below.py"]
    assert summary["below_threshold_text"] == ["below.py: 69.99%"]
    assert summary["overall_status"] == "FAIL"

    exact_only = build_coverage_summary([("exact.py", 70.0)])
    assert exact_only["overall_status"] == "PASS"
    assert exact_only["all_passed"] is True
    assert exact_only["failed"] == []
    assert exact_only["below_threshold_text"] == []


def test_coverage_summary_exact_threshold_70_point_0_boundary_passes():
    from qa_evidence import build_coverage_summary

    summary = build_coverage_summary([("exact.py", 70.0)])

    assert summary["threshold"] == 70.0
    assert isinstance(summary["threshold"], float)
    assert summary["modules"] == [
        {
            "module": "exact.py",
            "percentage": 70.0,
            "line_coverage_percent": 70.0,
            "passed": True,
            "status": "PASS",
        }
    ]
    assert summary["passed"] == ["exact.py"]
    assert summary["failed"] == []
    assert summary["pass_count"] == 1
    assert summary["fail_count"] == 0
    assert summary["below_threshold"] == []
    assert summary["below_threshold_text"] == []
    assert summary["below_threshold_modules"] == []
    assert summary["below_threshold_count"] == 0
    assert summary["overall_status"] == "PASS"
    assert summary["all_passed"] is True

    just_below = build_coverage_summary([("just_below.py", 69.999999)])

    assert just_below["modules"][0]["status"] == "FAIL"
    assert just_below["modules"][0]["passed"] is False
    # The default :g precision rounds the display, not the comparison.
    assert just_below["below_threshold_text"] == ["just_below.py: 70%"]
    assert just_below["overall_status"] == "FAIL"
    assert just_below["all_passed"] is False


def test_coverage_summary_empty_module_list_reports_passing_empty_summary():
    from qa_evidence import build_coverage_summary

    for empty in ([], {}, iter(())):
        summary = build_coverage_summary(empty)

        assert summary["threshold"] == 70.0
        assert isinstance(summary["threshold"], float)
        assert summary["modules"] == []
        assert summary["passed"] == []
        assert summary["failed"] == []
        assert summary["pass_count"] == 0
        assert summary["fail_count"] == 0
        assert summary["below_threshold"] == []
        assert summary["below_threshold_text"] == []
        assert summary["below_threshold_modules"] == []
        assert summary["below_threshold_count"] == 0
        assert summary["overall_status"] == "PASS"
        assert summary["all_passed"] is True


def test_coverage_summary_explicitly_lists_multiple_failing_modules_with_percentages():
    from qa_evidence import build_coverage_summary

    summary = build_coverage_summary(
        [
            ("passing.py", 70.0),
            ("failing_a.py", 69.5),
            ("failing_b.py", 40.0),
        ]
    )

    assert summary["overall_status"] == "FAIL"
    assert summary["failed"] == ["failing_a.py", "failing_b.py"]
    assert summary["pass_count"] == 1
    assert summary["fail_count"] == 2
    assert summary["below_threshold_count"] == 2
    assert summary["below_threshold_text"] == [
        "failing_a.py: 69.5%",
        "failing_b.py: 40%",
    ]
    assert summary["below_threshold_modules"] == ["failing_a.py", "failing_b.py"]
    assert [
        (record["module"], record["percentage"])
        for record in summary["below_threshold"]
    ] == [("failing_a.py", 69.5), ("failing_b.py", 40.0)]
