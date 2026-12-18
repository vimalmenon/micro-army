import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, call, patch

import httpx
import main
import pytest


@pytest.fixture
def clio_client():
    client = MagicMock()
    client.__aenter__.return_value.get = AsyncMock()
    with patch.object(main.httpx, "AsyncClient", return_value=client) as factory:
        yield factory, client.__aenter__.return_value.get


def test_startup_clio_check_raises_when_clio_unreachable(clio_client):
    _, get = clio_client
    get.side_effect = httpx.ConnectError("refused")

    with pytest.raises(
        main.ClioUnreachableError, match="Clio unreachable at startup: .*refused"
    ):
        asyncio.run(main.build_clio_startup_check("http://clio.test"))


def test_startup_clio_check_raises_for_non_200_response(clio_client):
    _, get = clio_client
    get.return_value = httpx.Response(503)

    with pytest.raises(
        main.ClioUnreachableError, match="Clio unreachable at startup: .*503"
    ):
        asyncio.run(main.build_clio_startup_check("http://clio.test"))


def test_startup_clio_check_success_returns_ok_and_url(clio_client):
    factory, get = clio_client
    get.return_value = httpx.Response(200)

    result = asyncio.run(main.build_clio_startup_check("http://clio.test/"))

    assert result == {"status": "ok", "url": "http://clio.test"}
    factory.assert_called_once_with(timeout=10.0)
    get.assert_awaited_once_with("http://clio.test/health")


def test_run_batch_startup_failure_processes_no_records():
    processor = AsyncMock()
    startup = AsyncMock(side_effect=main.ClioUnreachableError("down"))
    records = [{"id": "r1"}, {"id": "r2"}]

    with pytest.raises(main.ClioUnreachableError):
        asyncio.run(main.run_batch(records, processor, startup_check=startup))

    processor.assert_not_awaited()
    startup.assert_awaited_once()


def test_run_batch_success_processes_records_and_continues_on_record_failure(caplog):
    startup = AsyncMock(return_value={"status": "ok"})
    processor = AsyncMock(side_effect=[{"ok": 1}, RuntimeError("bad record"), {"ok": 3}])
    records = [{"id": "1"}, {"id": "2"}, {"id": "3"}]

    with caplog.at_level(logging.ERROR, logger=main.__name__):
        result = asyncio.run(main.run_batch(records, processor, startup_check=startup))

    assert result == {"processed": 2, "failed": 1}
    startup.assert_awaited_once()
    assert processor.await_args_list == [call(record) for record in records]
    assert "bad record" in caplog.text


def test_main_exits_nonzero_when_startup_check_fails(monkeypatch, caplog):
    startup = AsyncMock(side_effect=main.ClioUnreachableError("clio down"))
    monkeypatch.setattr(main, "build_clio_startup_check", startup)

    assert main.main([]) == 1
    assert "startup Clio check failed: clio down" in caplog.text

    startup.side_effect = None
    startup.return_value = {"status": "ok"}
    assert main.main([]) == 0
