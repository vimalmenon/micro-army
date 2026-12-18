from services.mnemosyne.src.models import ComplianceReport


def test_compliance_report_is_importable_from_models_package():
    assert ComplianceReport.__name__ == "ComplianceReport"


def test_compliance_report_serializes_exact_snake_case_keys():
    report = ComplianceReport(missing_acceptance_criteria=2, unparented_stories=1)

    assert report.model_dump() == {
        "missing_acceptance_criteria": 2,
        "unparented_stories": 1,
    }


def test_compliance_report_fields_default_to_zero():
    report = ComplianceReport()

    assert report.missing_acceptance_criteria == 0
    assert report.unparented_stories == 0
    assert report.model_dump() == {
        "missing_acceptance_criteria": 0,
        "unparented_stories": 0,
    }
