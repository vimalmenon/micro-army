import asyncio
import logging
from unittest.mock import AsyncMock, patch

import main


def test_disk_hygiene_route_returns_freed_bytes():
    helper = AsyncMock(return_value=2048)
    with patch.object(main.disk_hygiene, "run_disk_hygiene", helper):
        response = asyncio.run(
            main.disk_hygiene_route(main.DiskHygieneRequest(dry_run=False))
        )

    assert response.freed_bytes == 2048
    assert response.error is None
    helper.assert_awaited_once_with(dry_run=False)


def test_disk_hygiene_route_fails_soft(caplog):
    helper = AsyncMock(side_effect=RuntimeError("cleanup failed"))
    with (
        patch.object(main.disk_hygiene, "run_disk_hygiene", helper),
        caplog.at_level(logging.ERROR, logger=main.__name__),
    ):
        response = asyncio.run(
            main.disk_hygiene_route(main.DiskHygieneRequest(dry_run=False))
        )

    assert response.freed_bytes == 0
    assert response.error == "cleanup failed"
    assert (main.__name__, logging.ERROR, "Disk hygiene failed: cleanup failed") in (
        caplog.record_tuples
    )
    helper.assert_awaited_once_with(dry_run=False)


def test_disk_hygiene_route_defaults_to_live_cleanup_and_maps_dict_result():
    helper = AsyncMock(return_value={"freed_bytes": 99, "error": None})
    with patch.object(main.disk_hygiene, "run_disk_hygiene", helper):
        response = asyncio.run(main.disk_hygiene_route(None))

    assert response.freed_bytes == 99
    assert response.error is None
    helper.assert_awaited_once_with(dry_run=False)
