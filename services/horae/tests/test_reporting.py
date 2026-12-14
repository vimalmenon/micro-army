import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pytest

import reporting


def _fake_client(response: httpx.Response):
    transport = httpx.MockTransport(lambda req: response)
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = transport
        return real(*args, **kwargs)

    return factory


def _result() -> dict:
    return {"status": "success", "duration_ms": 1, "body": {}, "error": None}


def test_telegram_reporter_sent() -> None:
    with patch(
        "reporting.httpx.AsyncClient", side_effect=_fake_client(httpx.Response(200))
    ):
        result = asyncio.run(reporting.TelegramReporter().send("job", _result()))
    assert result == "sent"


def test_telegram_reporter_failed_on_http_error() -> None:
    with patch(
        "reporting.httpx.AsyncClient", side_effect=_fake_client(httpx.Response(500))
    ):
        result = asyncio.run(reporting.TelegramReporter().send("job", _result()))
    assert result == "failed"


def test_telegram_reporter_failed_on_exception() -> None:
    with patch("reporting.httpx.AsyncClient", side_effect=Exception("boom")):
        result = asyncio.run(reporting.TelegramReporter().send("job", _result()))
    assert result == "failed"


def test_none_reporter() -> None:
    assert asyncio.run(reporting.NoneReporter().send("job", _result())) == "none"


def test_email_reporter_no_recipient() -> None:
    assert (
        asyncio.run(reporting.EmailReporter(None).send("job", _result()))
        == "no-recipient"
    )


def test_email_reporter_sent() -> None:
    with patch(
        "reporting.httpx.AsyncClient", side_effect=_fake_client(httpx.Response(200))
    ):
        result = asyncio.run(reporting.EmailReporter("a@b.com").send("job", _result()))
    assert result == "sent"


def test_build_reporter() -> None:
    assert isinstance(
        reporting.build_reporter("telegram", None), reporting.TelegramReporter
    )
    assert isinstance(reporting.build_reporter("none", None), reporting.NoneReporter)
    assert isinstance(
        reporting.build_reporter("email", "a@b.com"), reporting.EmailReporter
    )
    with pytest.raises(ValueError):
        reporting.build_reporter("bogus", None)


def test_format_report_success() -> None:
    result = reporting.format_report(
        "story-classifier",
        {
            "status": "success",
            "duration_ms": 5,
            "body": {"classified": 3, "by_feature": {"Oracle": 2}},
            "error": None,
        },
    )
    assert "story-classifier" in result
    assert "success" in result
    assert "Oracle" in result


def test_format_report_escapes_html() -> None:
    result = reporting.format_report(
        "x", {"status": "failed", "error": "<script>", "duration_ms": 0}
    )
    assert "&lt;script&gt;" in result
    assert "<script>" not in result


def test_report_fail_soft() -> None:
    with patch("reporting.build_reporter", side_effect=ValueError("bad")):
        result = asyncio.run(reporting.report("j", "bogus", None, {}))
    assert result == "failed"


def test_report_delegates() -> None:
    with patch("reporting.build_reporter") as build:
        build.return_value.send = AsyncMock(return_value="sent")
        result = asyncio.run(reporting.report("j", "telegram", None, {}))
    assert result == "sent"
