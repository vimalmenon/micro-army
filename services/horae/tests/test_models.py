import pytest
from models import (
    CronJobConfig,
    CronJobListResponse,
    EnableRequest,
    JobUpdateRequest,
)
from pydantic import ValidationError


def test_cron_job_config_defaults() -> None:
    """CronJobConfig applies the expected defaults."""
    job = CronJobConfig(
        name="job",
        cron_expr="0 * * * *",
        target_type="service_command",
        target="classify_story_features",
        created_at="now",
        updated_at="now",
    )
    assert job.timezone == "Asia/Hong_Kong"
    assert job.enabled is True
    assert job.reporting_medium == "telegram"


def test_cron_job_list_response_wraps_items() -> None:
    """CronJobListResponse wraps jobs under items."""
    job = CronJobConfig(
        name="job",
        cron_expr="0 * * * *",
        target_type="service_command",
        target="classify_story_features",
        created_at="now",
        updated_at="now",
    )
    response = CronJobListResponse(items=[job])
    assert response.items == [job]


def test_job_update_rejects_invalid_reporting_medium() -> None:
    """JobUpdateRequest rejects unsupported reporting media."""
    with pytest.raises(ValidationError):
        JobUpdateRequest(
            cron_expr="0 * * * *",
            target_type="service_command",
            target="classify_story_features",
            reporting_medium="pager",
        )


def test_enable_request_requires_bool() -> None:
    """EnableRequest requires its enabled field."""
    with pytest.raises(ValidationError):
        EnableRequest()
