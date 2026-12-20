from models import DailyReport, Report, ReportModel, RetroReport

DURATION_FIELDS = (
    "median_grooming_duration",
    "mean_grooming_duration",
    "median_cycle_duration",
    "mean_cycle_duration",
)


def test_report_model_duration_fields_default_to_none():
    model = Report()
    for field in DURATION_FIELDS:
        assert field in Report.model_fields
        assert model.model_dump()[field] is None


def test_report_model_accepts_optional_duration_values():
    report = Report(
        median_grooming_duration=1.5,
        mean_grooming_duration=2.5,
        median_cycle_duration=3.5,
        mean_cycle_duration=4.5,
    )
    assert report.median_grooming_duration == 1.5
    assert report.mean_grooming_duration == 2.5
    assert report.median_cycle_duration == 3.5
    assert report.mean_cycle_duration == 4.5


def test_report_model_existing_defaults_and_instantiation_without_duration():
    report = Report(day="2026-12-18")
    assert report.day == "2026-12-18"
    assert report.groomed == 0
    assert report.completed == 0
    assert report.no_data is False
    assert report.line == ""
    assert report.metrics == {}
    assert report.bullets == []
    assert report.qa_pass == 0
    assert report.qa_fail == 0
    assert report.qa_results == []
    assert ReportModel is Report
    assert DailyReport is Report
    assert RetroReport is Report
