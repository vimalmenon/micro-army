def test_health(client) -> None:
    """Health reports the Horae service as ready."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["service"] == "horae"
    assert response.json()["status"] == "ok"


def test_list_jobs(client) -> None:
    """The seeded registry contains four jobs."""
    response = client.get("/api/v1/jobs")
    assert response.status_code == 200
    items = response.json()["items"]
    assert isinstance(items, list)
    assert len(items) == 4
    for item in items:
        assert item["name"]
        assert item["cron_expr"]
        assert item["target_type"]
        assert item["target"]
        assert item["reporting_medium"]
        assert item["enabled"] is True


def test_get_job(client) -> None:
    """A seeded job can be retrieved by name."""
    response = client.get("/api/v1/jobs/story-classifier")
    assert response.status_code == 200
    assert response.json()["name"] == "story-classifier"


def test_get_missing_job(client) -> None:
    """Unknown jobs return not found."""
    assert client.get("/api/v1/jobs/nope").status_code == 404


def test_update_job(client, monkeypatch) -> None:
    """A valid job update is persisted."""
    monkeypatch.setattr("main.settings.api_key", "test-key")
    response = client.put(
        "/api/v1/jobs/story-classifier",
        headers={"X-API-Key": "test-key", "X-Actor": "vimal"},
        json={
            "cron_expr": "15 */12 * * *",
            "timezone": "UTC",
            "target_type": "service_command",
            "target": "classify_story_features",
            "reporting_medium": "telegram",
            "enabled": True,
        },
    )
    assert response.status_code == 200
    assert response.json()["job"]["cron_expr"] == "15 */12 * * *"


def test_update_rejects_six_field_cron(client, monkeypatch) -> None:
    """Six-field cron expressions are rejected."""
    monkeypatch.setattr("main.settings.api_key", "test-key")
    response = client.put(
        "/api/v1/jobs/story-classifier",
        headers={"X-API-Key": "test-key"},
        json={
            "cron_expr": "0 * * * * *",
            "target_type": "service_command",
            "target": "classify_story_features",
        },
    )
    assert 400 <= response.status_code < 500


def test_update_rejects_timezone(client, monkeypatch) -> None:
    """Unsupported timezones are rejected."""
    monkeypatch.setattr("main.settings.api_key", "test-key")
    response = client.put(
        "/api/v1/jobs/story-classifier",
        headers={"X-API-Key": "test-key"},
        json={
            "cron_expr": "0 * * * *",
            "timezone": "America/New_York",
            "target_type": "service_command",
            "target": "classify_story_features",
        },
    )
    assert response.status_code == 400


def test_update_rejects_target(client, monkeypatch) -> None:
    """Targets outside the allowlist are rejected."""
    monkeypatch.setattr("main.settings.api_key", "test-key")
    response = client.put(
        "/api/v1/jobs/story-classifier",
        headers={"X-API-Key": "test-key"},
        json={
            "cron_expr": "0 * * * *",
            "target_type": "service_command",
            "target": "rm -rf /",
        },
    )
    assert response.status_code == 400


def test_update_requires_api_key(client, monkeypatch) -> None:
    """Protected updates require the configured API key."""
    monkeypatch.setattr("main.settings.api_key", "test-key")
    response = client.put(
        "/api/v1/jobs/story-classifier",
        json={
            "cron_expr": "0 * * * *",
            "target_type": "service_command",
            "target": "classify_story_features",
        },
    )
    assert response.status_code == 401


def test_disable_job(client, monkeypatch) -> None:
    """A job can be disabled."""
    monkeypatch.setattr("main.settings.api_key", "test-key")
    response = client.patch(
        "/api/v1/jobs/story-classifier",
        headers={"X-API-Key": "test-key", "X-Actor": "vimal"},
        json={"enabled": False},
    )
    assert response.status_code == 200
    assert response.json()["job"]["enabled"] is False


def test_disable_requires_api_key(client, monkeypatch) -> None:
    """Protected enable changes require the configured API key."""
    monkeypatch.setattr("main.settings.api_key", "test-key")
    response = client.patch(
        "/api/v1/jobs/story-classifier",
        json={"enabled": False},
    )
    assert response.status_code == 401
