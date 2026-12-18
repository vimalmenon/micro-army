import logging
from datetime import date

from main import RETRO_APP, RETRO_LABEL


def test_daily_retro_rerun_updates_description_and_bumps_updated_at(
    client, mock_clio, caplog
):
    title = f"Retro — {date.today().isoformat()}"
    with caplog.at_level(logging.INFO, logger="main"):
        first = client.post("/api/v1/retro/daily", params={"description": "first run"})
        assert first.status_code == 200, first.text
        created = first.json()
        assert created["action"] == "created"
        identifier = created["id"]
        first_updated_at = created["updated_at"]

        second = client.post(
            "/api/v1/retro/daily", params={"description": "second run"}
        )
    assert second.status_code == 200, second.text
    updated = second.json()
    assert updated["action"] == "updated"
    assert updated["id"] == identifier
    assert updated["description"] == "second run"
    assert updated["title"] == title
    assert updated["updated_at"] != first_updated_at

    retro_items = [
        item for (app, _), item in mock_clio.store.items() if app == RETRO_APP
    ]
    assert len(retro_items) == 1
    stored = retro_items[0]
    assert stored["id"] == identifier
    assert stored["description"] == "second run"
    assert stored["labels"] == [RETRO_LABEL]
    assert stored["created_at"]
    assert stored["updated_at"] == updated["updated_at"]
    assert stored["updated_at"] != first_updated_at
    assert any(
        "updated daily retro story" in record.getMessage()
        for record in caplog.records
        if record.levelno == logging.INFO
    )
