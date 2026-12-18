import json
import logging
from io import StringIO

from correlation import CorrelationIdMiddleware, get_correlation_id
from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient
from log_config import CorrelationIdFilter, JSONFormatter


def make_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(CorrelationIdMiddleware)

    @app.get("/")
    async def root() -> dict[str, str | None]:
        return {"correlation_id": get_correlation_id()}

    return app


def test_inbound_correlation_id_is_used_and_echoed() -> None:
    client = TestClient(make_app())

    response = client.get("/", headers={"X-Correlation-ID": "incoming-123"})

    assert response.status_code == 200
    assert response.json() == {"correlation_id": "incoming-123"}
    assert response.headers["X-Correlation-ID"] == "incoming-123"


def test_request_id_is_used_as_fallback() -> None:
    client = TestClient(make_app())

    response = client.get("/", headers={"X-Request-ID": "legacy-456"})

    assert response.json() == {"correlation_id": "legacy-456"}
    assert response.headers["X-Correlation-ID"] == "legacy-456"


def test_missing_id_is_generated_and_echoed() -> None:
    client = TestClient(make_app())

    response = client.get("/")

    generated_id = response.headers["X-Correlation-ID"]
    assert len(generated_id) == 32
    assert response.json()["correlation_id"] == generated_id


def test_request_id_is_echoed_on_response() -> None:
    response = TestClient(make_app()).get("/", headers={"X-Request-ID": "legacy-456"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == response.json()["correlation_id"]
    assert response.headers["X-Request-ID"] == "legacy-456"


def test_correlation_id_is_echoed_on_both_headers() -> None:
    app = make_app()

    @app.get("/with-headers")
    async def with_headers() -> Response:
        return Response(
            headers={
                "X-Correlation-ID": "stale-correlation",
                "X-Request-ID": "stale-id",
            }
        )

    response = TestClient(app).get(
        "/with-headers",
        headers={"X-Correlation-ID": "incoming-123", "X-Request-ID": "legacy-456"},
    )

    assert response.status_code == 200
    assert response.headers.get_list("X-Correlation-ID") == ["incoming-123"]
    assert response.headers.get_list("X-Request-ID") == ["incoming-123"]


def test_request_id_echoed_on_401_from_auth_dependency() -> None:
    app = make_app()

    @app.get("/protected")
    async def protected() -> None:
        raise HTTPException(status_code=401, detail="Unauthorized")

    response = TestClient(app).get("/protected", headers={"X-Request-ID": "auth-123"})

    assert response.status_code == 401
    assert response.headers["X-Request-ID"] == "auth-123"


def test_generated_id_echoed_on_request_id_header() -> None:
    response = TestClient(make_app()).get("/")

    assert response.status_code == 200
    generated_id = response.headers["X-Correlation-ID"]
    assert len(generated_id) == 32
    assert response.headers["X-Request-ID"] == generated_id


def test_logging_filter_adds_correlation_id() -> None:
    app = make_app()
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JSONFormatter("test"))
    handler.addFilter(CorrelationIdFilter())

    logger = logging.getLogger("test-correlation")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

    @app.get("/logged")
    async def logged() -> dict[str, str | None]:
        logger.info("inside")
        return {"correlation_id": get_correlation_id()}

    try:
        response = TestClient(app).get(
            "/logged", headers={"X-Correlation-ID": "log-789"}
        )
        assert response.status_code == 200
        record = json.loads(stream.getvalue().strip())
        assert record["correlation_id"] == "log-789"
    finally:
        logger.removeHandler(handler)


def test_correlation_id_filter_injects_id_for_new_apply_info_log_message() -> None:
    app = make_app()
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JSONFormatter("orpheus"))
    handler.addFilter(CorrelationIdFilter())

    # The formatter can also read the request context, so check the record first.
    def verify_injected_id(record: logging.LogRecord) -> bool:
        assert getattr(record, "correlation_id", None) == "corr-2655-test"
        return True

    handler.addFilter(verify_injected_id)

    logger = logging.getLogger("test-correlation-apply")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    @app.get("/apply-log")
    async def apply_log() -> dict[str, str | None]:
        logger.info("Applied put_item for %s", "story/r1")
        return {"correlation_id": get_correlation_id()}

    logger.addHandler(handler)
    try:
        response = TestClient(app).get(
            "/apply-log", headers={"X-Correlation-ID": "corr-2655-test"}
        )
        assert response.status_code == 200
        assert response.json()["correlation_id"] == "corr-2655-test"

        entry = json.loads(stream.getvalue().strip())
        assert entry["correlation_id"] == "corr-2655-test"
        assert entry["message"] == "Applied put_item for story/r1"
        assert entry["level"] == "INFO"
        assert entry["service"] == "orpheus"
    finally:
        logger.removeHandler(handler)
