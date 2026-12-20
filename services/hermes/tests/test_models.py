import pytest
from pydantic import BaseModel, ValidationError

from models import (
    DiskHygieneRequest,
    DiskHygieneResponse,
    HealthResponse,
    SendMessageRequest,
    SendMessageResponse,
)


def test_disk_hygiene_response():
    response = DiskHygieneResponse(freed_bytes=1234)
    assert response.freed_bytes == 1234
    assert response.error is None
    assert response.model_dump() == {"freed_bytes": 1234, "error": None}

    degraded = DiskHygieneResponse(freed_bytes=0, error="cleanup failed")
    assert degraded.model_dump() == {"freed_bytes": 0, "error": "cleanup failed"}
    assert DiskHygieneResponse().model_dump() == {"freed_bytes": 0, "error": None}

    with pytest.raises(ValidationError):
        DiskHygieneResponse(freed_bytes=-1)


def test_disk_hygiene_request():
    assert DiskHygieneRequest().model_dump() == {"dry_run": False}
    assert DiskHygieneRequest(dry_run=True).model_dump() == {"dry_run": True}
    assert DiskHygieneRequest.model_validate({"dry_run": "true"}).dry_run is True


def test_existing_models_are_base_models():
    # The imports above also verify that the models module loads.
    for model in (HealthResponse, SendMessageRequest, SendMessageResponse):
        assert issubclass(model, BaseModel)


def test_health_response_defaults():
    assert HealthResponse().model_dump() == {"status": "ok", "service": "hermes"}


def test_send_message_request():
    assert SendMessageRequest(
        text="x", chat_id="123", parse_mode="HTML"
    ).model_dump() == {"text": "x", "chat_id": "123", "parse_mode": "HTML"}
    assert SendMessageRequest(text="x" * 4096).text == "x" * 4096


@pytest.mark.parametrize("text", ["", "x" * 4097], ids=["empty", "too-long"])
def test_send_message_request_rejects_out_of_range_text(text):
    with pytest.raises(ValidationError):
        SendMessageRequest(text=text)


def test_send_message_response():
    assert SendMessageResponse(message_id=1, chat_id="123").model_dump() == {
        "message_id": 1,
        "chat_id": "123",
        "status": "sent",
        "sent_at": "",
    }

    with pytest.raises(ValidationError):
        SendMessageResponse(chat_id="123")
    with pytest.raises(ValidationError):
        SendMessageResponse(message_id=1)
