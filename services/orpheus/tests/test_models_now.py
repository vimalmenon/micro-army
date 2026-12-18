import inspect
from datetime import datetime, timedelta, timezone

import models


def test_now_helper_is_module_level_annotated_and_documented():
    helper = getattr(models, "_now", None)

    assert callable(helper)
    assert helper is models._now
    signature = inspect.signature(helper)
    assert not signature.parameters
    assert signature.return_annotation in (str, "str")
    assert helper.__doc__ and helper.__doc__.strip()


def test_now_helper_returns_iso_utc_string_parseable_by_fromisoformat(monkeypatch):
    fixed = datetime(2026, 12, 18, 9, 30, 15, 123456, tzinfo=timezone.utc)

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed if tz is timezone.utc else fixed.replace(tzinfo=None)

    monkeypatch.setattr(models, "datetime", FixedDatetime)

    value = models._now()

    assert isinstance(value, str)
    assert value == fixed.isoformat()
    parsed = datetime.fromisoformat(value)
    assert parsed == fixed
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == timedelta(0)


def test_now_helper_live_value_is_parseable_utc_iso_string():
    before = datetime.now(timezone.utc)
    value = models._now()
    after = datetime.now(timezone.utc)

    assert isinstance(value, str)
    parsed = datetime.fromisoformat(value)
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == timedelta(0)
    assert before <= parsed <= after


def test_models_source_uses_datetime_now_timezone_utc_isoformat():
    source = inspect.getsource(models._now)

    assert "datetime.now(timezone.utc).isoformat()" in source
