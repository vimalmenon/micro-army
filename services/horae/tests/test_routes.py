from unittest.mock import AsyncMock, patch


def test_health(client) -> None:
    """Health reports the Horae service as ready."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["service"] == "horae"
    assert response.json()["status"] == "ok"


def test_list_jobs(client) -> None:
    """The seeded registry contains twenty-two jobs."""
    response = client.get("/api/v1/jobs")
    assert response.status_code == 200
    items = response.json()["items"]
    assert isinstance(items, list)
    assert len(items) == 24
    assert {item["name"] for item in items} == {
        "agent-self-improvement-daily",
        "agent-self-improvement-alerts",
        "story-classifier",
        "scope-drift",
        "scope-profile-health",
        "backlog-cleanup",
        "grooming-pass",
        "mnemosyne-backup",
        "mnemosyne-restore-check",
        "oracle-parameter-review",
        "scope-allocation-proposal",
        "code-analysis-sweep",
        "qa-feature-scan",
        "dependency-map-drift",
        "site-review-home",
        "site-review-vimalmenon",
        "suggest-next-refresh",
        "ux-story-generator",
        "daily-digest",
        "health-alert-check",
        "story-finisher",
        "ai-po-digest",
        "weight-check-reminder",
        "weekly-backup-check",
    }
    for item in items:
        assert item["name"]
        assert item["cron_expr"]
        assert item["target_type"]
        assert item["target"]
        assert item["reporting_medium"]
        assert item["enabled"] is True


def test_k8s_only_jobs_registered_with_manifest_metadata(client) -> None:
    response = client.get("/api/v1/jobs")
    assert response.status_code == 200
    jobs = {item["name"]: item for item in response.json()["items"]}

    hk = "Asia/Hong_Kong"
    for name, cron_expr, timezone, target, reporting_medium in (
        ("grooming-pass", "*/25 * * * *", hk, "grooming_pass", "none"),
        ("mnemosyne-backup", "0 3 * * *", hk, "mnemosyne_backup", "none"),
        ("mnemosyne-restore-check", "0 4 * * 0", hk, "mnemosyne_restore_check", "none"),
        ("oracle-parameter-review", "0 3 * * *", hk, "oracle_parameter_review", "none"),
        (
            "scope-allocation-proposal",
            "0 5 * * *",
            hk,
            "scope_allocation_proposal",
            "none",
        ),
        ("code-analysis-sweep", "0 * * * *", hk, "code_analysis_sweep", "none"),
        ("qa-feature-scan", "30 4 * * *", hk, "qa_feature_scan", "none"),
        ("site-review-home", "0 6 * * 1", hk, "site_review_home", "none"),
        ("site-review-vimalmenon", "0 6 * * 1", hk, "site_review_vimalmenon", "none"),
        ("suggest-next-refresh", "15 * * * *", hk, "suggest_next_refresh", "none"),
        ("ux-story-generator", "0 */3 * * *", hk, "ux_story_generator", "none"),
        ("daily-digest", "0 4 * * *", "UTC", "daily_digest", "none"),
        (
            "agent-self-improvement-daily",
            "0 2 * * *",
            hk,
            "agent_self_improvement_daily",
            "none",
        ),
        (
            "agent-self-improvement-alerts",
            "30 * * * *",
            hk,
            "agent_self_improvement_alerts",
            "none",
        ),
        ("health-alert-check", "*/15 * * * *", hk, "health_alert_check", "none"),
        ("story-finisher", "*/15 * * * *", hk, "story_finisher", "telegram"),
        ("ai-po-digest", "30 8 * * *", hk, "ai_po_digest", "telegram"),
        ("weight-check-reminder", "15 6 * * 1", hk, "weight_check_reminder", "none"),
        ("weekly-backup-check", "0 10 * * 6", hk, "weekly_backup_check", "telegram"),
    ):
        job = jobs[name]
        assert job["cron_expr"] == cron_expr
        assert job["timezone"] == timezone
        assert job["enabled"] is True
        assert job["target_type"] == "service_command"
        assert job["target"] == target
        assert job["reporting_medium"] == reporting_medium
        assert job["reporting_target"] is None
        assert job["last_run_at"] is None
        assert job["last_status"] is None
        assert job["last_duration_ms"] is None

        response = client.get(f"/api/v1/jobs/{name}")
        assert response.status_code == 200
        assert response.json()["name"] == name


def test_get_job(client) -> None:
    """A seeded job can be retrieved by name."""
    response = client.get("/api/v1/jobs/story-classifier")
    assert response.status_code == 200
    assert response.json()["name"] == "story-classifier"


def test_get_missing_job(client) -> None:
    """Unknown jobs return not found."""
    assert client.get("/api/v1/jobs/nope").status_code == 404


def test_cron_preview_post(client) -> None:
    response = client.post(
        "/api/v1/cron/preview",
        json={"cron_expr": "0 6 * * *", "timezone": "Asia/Hong_Kong"},
    )
    assert response.status_code == 200
    assert response.json()["description"] == "Every day at 06:00"
    assert len(response.json()["next_runs"]) == 5
    assert all("+08:00" in run for run in response.json()["next_runs"])


def test_cron_preview_get(client) -> None:
    response = client.get(
        "/api/v1/jobs/preview",
        params={"cron_expr": "0 6 * * *", "timezone": "UTC"},
    )
    assert response.status_code == 200
    assert response.json()["description"] == "Every day at 06:00"


def test_cron_preview_rejects_invalid_input(client) -> None:
    for path, payload in (
        ("/api/v1/cron/preview", {"cron_expr": "0 0 31 2 *", "timezone": "UTC"}),
        ("/api/v1/cron/preview", {"cron_expr": "0 6 * * *", "timezone": "Mars"}),
    ):
        response = client.post(path, json=payload)
        assert response.status_code == 400
    assert (
        "never fires"
        in client.get(
            "/api/v1/jobs/preview",
            params={"cron_expr": "0 0 31 2 *", "timezone": "UTC"},
        ).json()["detail"]
    )


def test_update_rejects_never_fire_without_changing_job(client, monkeypatch) -> None:
    monkeypatch.setattr("main.settings.api_key", "test-key")
    before = client.get("/api/v1/jobs/story-classifier").json()
    response = client.put(
        "/api/v1/jobs/story-classifier",
        headers={"X-API-Key": "test-key"},
        json={
            "cron_expr": "0 0 31 2 *",
            "timezone": "UTC",
            "target_type": "service_command",
            "target": "classify_story_features",
        },
    )
    assert response.status_code == 400
    assert "never fires" in response.json()["detail"]
    assert client.get("/api/v1/jobs/story-classifier").json() == before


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


def test_dispatch_job_success(client, monkeypatch) -> None:
    """A dispatch result is recorded and reported."""
    monkeypatch.setattr("main.settings.api_key", "test-key")
    with (
        patch(
            "main.run_dispatch",
            new=AsyncMock(
                return_value={
                    "status": "success",
                    "duration_ms": 1,
                    "body": {"classified": 1},
                    "error": None,
                }
            ),
        ),
        patch(
            "main.record_run",
            new=AsyncMock(return_value={"last_run_at": "2026-01-01T00:00:00+00:00"}),
        ),
        patch("main.report", new=AsyncMock(return_value="sent")),
    ):
        response = client.post(
            "/api/v1/dispatch/story-classifier", headers={"X-API-Key": "test-key"}
        )
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert response.json()["report_status"] == "sent"


def test_dispatch_unknown_job(client, monkeypatch) -> None:
    """Unknown jobs return not found."""
    monkeypatch.setattr("main.settings.api_key", "test-key")
    response = client.post("/api/v1/dispatch/nope", headers={"X-API-Key": "test-key"})
    assert response.status_code == 404


def test_dispatch_requires_api_key(client, monkeypatch) -> None:
    """Dispatch requires the configured API key."""
    monkeypatch.setattr("main.settings.api_key", "test-key")
    response = client.post("/api/v1/dispatch/story-classifier")
    assert response.status_code == 401


def test_dispatch_disabled_job(client, monkeypatch) -> None:
    """Disabled jobs do not dispatch."""
    monkeypatch.setattr("main.settings.api_key", "test-key")
    with patch(
        "main.get_job",
        new=AsyncMock(return_value={"name": "story-classifier", "enabled": False}),
    ):
        response = client.post(
            "/api/v1/dispatch/story-classifier", headers={"X-API-Key": "test-key"}
        )
    assert response.status_code == 200
    assert response.json()["status"] == "disabled"
