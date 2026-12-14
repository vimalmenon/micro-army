import asyncio
from unittest.mock import patch

from audit import record_audit


def test_record_audit_writes_item(mock_clio) -> None:
    """Audit records are persisted to the horae-audit app."""
    asyncio.run(
        record_audit(
            "story-classifier",
            "update",
            "vimal",
            {"enabled": True},
            {"enabled": False},
        )
    )

    items = [item for (app, _), item in mock_clio.store.items() if app == "horae-audit"]
    assert len(items) == 1
    assert items[0]["action"] == "update"
    assert items[0]["actor"] == "vimal"
    assert items[0]["before"] == {"enabled": True}
    assert items[0]["after"] == {"enabled": False}


def test_record_audit_is_fail_soft() -> None:
    """Audit failures do not propagate to callers."""
    with patch("clio_client.put_item", side_effect=RuntimeError("down")):
        assert asyncio.run(record_audit("job", "disable", "vimal", None, None)) is None
