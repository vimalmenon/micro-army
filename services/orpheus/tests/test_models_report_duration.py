from pydantic import BaseModel

from models import DurationReportResponse, ReportDurationResponse, ReportResponse


def test_report_response_duration_fields_are_optional():
    model = ReportResponse(
        median_grooming_duration=None,
        mean_grooming_duration=None,
        median_cycle_duration=None,
        mean_cycle_duration=None,
    )
    assert model.median_grooming_duration is None
    assert model.mean_grooming_duration is None
    assert model.median_cycle_duration is None
    assert model.mean_cycle_duration is None
    assert issubclass(ReportResponse, BaseModel)
    for field in (
        "median_grooming_duration",
        "mean_grooming_duration",
        "median_cycle_duration",
        "mean_cycle_duration",
    ):
        assert ReportResponse.model_fields[field].default is None


def test_report_response_defaults_and_float_values():
    assert ReportResponse().model_dump() == {
        "median_grooming_duration": None,
        "mean_grooming_duration": None,
        "median_cycle_duration": None,
        "mean_cycle_duration": None,
    }
    report = ReportResponse(median_grooming_duration=1.5, mean_cycle_duration=2.5)
    assert report.median_grooming_duration == 1.5
    assert report.mean_cycle_duration == 2.5
    assert ReportDurationResponse is ReportResponse
    assert DurationReportResponse is ReportResponse
