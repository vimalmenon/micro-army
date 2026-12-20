from models import (
    DiskCheckRequest,
    DiskUsageResponse,
    RootDiskCheckRequest,
    RootDiskCheckResponse,
    RootDiskRequest,
    RootDiskResponse,
    RootDiskStatusResponse,
)


def test_root_disk_check_response_exposes_usage_alert_and_optional_error():
    fields = RootDiskCheckResponse.model_fields

    assert set(fields) >= {"usage", "alert", "error"}
    check = RootDiskCheckResponse(usage=72.5, alert=True)
    assert check.usage == 72.5
    assert check.alert is True
    assert check.error is None

    failed = RootDiskCheckResponse(usage=0.0, alert=False, error="df failed")
    assert failed.error == "df failed"


def test_root_disk_check_request_defaults_and_alias_exports():
    request = RootDiskCheckRequest()
    assert request.path == "/"
    assert request.threshold_percent == 80.0
    assert RootDiskRequest is RootDiskCheckRequest
    assert DiskCheckRequest is RootDiskCheckRequest
    assert DiskUsageResponse is RootDiskCheckResponse
    assert RootDiskResponse is RootDiskCheckResponse
    assert RootDiskStatusResponse is RootDiskCheckResponse


def test_root_disk_models_validate_bounds():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        RootDiskCheckResponse(usage=101.0, alert=True)
    with pytest.raises(ValidationError):
        RootDiskCheckRequest(threshold_percent=-1)
