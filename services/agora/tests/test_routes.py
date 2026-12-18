import main
from fastapi.testclient import TestClient


def test_health_routes_return_the_same_shared_payload():
    client = TestClient(main.app)
    health = client.get("/health")
    v1_health = client.get("/v1/health")

    assert health.status_code == v1_health.status_code == 200
    payload = health.json()
    assert v1_health.json() == payload
    assert payload["service"] == "agora"
    assert payload["status"] == "ok"
    assert payload["liveness"]["status"] == "ok"
    assert payload["readiness"]["status"] == "ok"
    assert "upstreams" not in payload
