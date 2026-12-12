def test_health_endpoint_responds(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["service"] == "hestia"
    assert body["status"] in ("healthy", "degraded")
    assert "status" in body


def test_metrics_endpoint_returns_prometheus_text(client):
    r = client.get("/metrics")
    assert r.status_code == 200
    ctype = r.headers.get("content-type", "")
    assert "text/plain" in ctype
    text = r.text
    assert "# HELP" in text or "# TYPE" in text
    assert "http_requests_total" in text


def test_metrics_has_request_duration_histogram(client):
    client.get("/health")
    r = client.get("/metrics")
    assert "http_request_duration_seconds" in r.text


def test_health_response_is_json_and_content_type(client):
    r = client.get("/health")
    assert r.headers["content-type"].startswith("application/json")
