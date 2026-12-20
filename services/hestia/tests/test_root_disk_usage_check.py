from collections import namedtuple
from unittest.mock import patch

import pytest
import self_health

DiskUsage = namedtuple("DiskUsage", "total used free")


def _usage_for_percent(percent: float) -> DiskUsage:
    total = 1000
    used = int(total * percent / 100)
    return DiskUsage(total=total, used=used, free=total - used)


def test_root_disk_threshold_constant_is_80_percent():
    assert self_health.ROOT_DISK_USAGE_ALERT_THRESHOLD == 80.0
    assert self_health.ROOT_DISK_THRESHOLD_PERCENT == 80.0
    assert self_health.DISK_USAGE_ALERT_THRESHOLD == 80.0


@pytest.mark.parametrize("percent", [0.0, 50.0, 79.0, 79.9])
def test_root_disk_no_alert_below_80_percent(percent):
    with patch(
        "self_health.shutil.disk_usage", return_value=_usage_for_percent(percent)
    ) as disk_usage:
        result = self_health.check_root_disk_usage()

    disk_usage.assert_called_once_with("/")
    assert result["alert"] is False
    assert result["usage"] == pytest.approx(percent, abs=0.01)


@pytest.mark.parametrize("percent", [80.0, 81.0, 95.0])
def test_root_disk_alert_at_or_above_80_percent(percent):
    with patch(
        "self_health.shutil.disk_usage", return_value=_usage_for_percent(percent)
    ):
        result = self_health.check_root_disk_usage()

    assert result["alert"] is True
    assert result["usage"] == pytest.approx(percent, abs=0.01)


def test_root_disk_usage_helper_is_additive_to_existing_health_checks():
    assert self_health.check_root_disk_usage is self_health.get_root_disk_usage
    assert self_health.root_disk_usage_check is self_health.check_root_disk_usage
    assert self_health.disk_usage_check is self_health.check_root_disk_usage
