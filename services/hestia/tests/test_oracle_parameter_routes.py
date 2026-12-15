from unittest.mock import AsyncMock, patch


def test_update_parameter_persists_new_value(client, admin_headers):
    current = [
        {
            "key": "risk_appetite",
            "label": "Risk appetite",
            "value": "balanced",
            "description": "",
            "kind": "tunable",
            "read_only": False,
            "updated_at": "t",
            "updated_by": "u",
        }
    ]
    result = {
        "key": "risk_appetite",
        "label": "Risk appetite",
        "value": "aggressive",
        "description": "",
        "kind": "tunable",
        "read_only": False,
        "updated_at": "t2",
        "updated_by": "admin",
        "version": 2,
    }
    with patch("src.main.get_parameters", new=AsyncMock(return_value=current)), patch(
        "src.main.set_parameter", new=AsyncMock(return_value=result)
    ) as set_parameter, patch("src.main.record_parameter_change", new=AsyncMock()):
        response = client.put(
            "/api/v1/oracle/parameters/risk_appetite",
            json={"value": "aggressive"},
            headers=admin_headers,
        )

    assert response.status_code == 200
    set_parameter.assert_awaited_once()
    assert set_parameter.call_args.kwargs["value"] == "aggressive"


def test_update_parameter_rejects_scope_key(client, admin_headers):
    with patch(
        "src.main.get_parameters",
        new=AsyncMock(
            return_value=[
                {"key": "scope_text", "value": "x", "read_only": True, "kind": "scope"}
            ]
        ),
    ), patch("src.main.set_parameter", new=AsyncMock()) as set_parameter:
        response = client.put(
            "/api/v1/oracle/parameters/scope_text",
            json={"value": "y"},
            headers=admin_headers,
        )

    assert response.status_code == 400
    set_parameter.assert_not_called()


def test_update_parameter_rejects_unknown_key(client, admin_headers):
    with patch("src.main.get_parameters", new=AsyncMock(return_value=[])):
        response = client.put(
            "/api/v1/oracle/parameters/missing",
            json={"value": "value"},
            headers=admin_headers,
        )

    assert response.status_code == 404


def test_update_parameter_validates_risk_appetite_enum(client, admin_headers):
    current = [
        {
            "key": "risk_appetite",
            "value": "balanced",
            "read_only": False,
            "kind": "tunable",
        }
    ]
    with patch("src.main.get_parameters", new=AsyncMock(return_value=current)), patch(
        "src.main.set_parameter", new=AsyncMock()
    ) as set_parameter:
        response = client.put(
            "/api/v1/oracle/parameters/risk_appetite",
            json={"value": "yolo"},
            headers=admin_headers,
        )

    assert response.status_code == 400
    set_parameter.assert_not_called()


def test_list_versions_returns_items(client, admin_headers):
    versions = [
        {"version": 1, "value": "v1", "is_current": False},
        {"version": 2, "value": "v2", "is_current": True},
    ]
    with patch(
        "src.main.list_parameter_versions", new=AsyncMock(return_value=versions)
    ):
        response = client.get(
            "/api/v1/oracle/parameters/risk_appetite/versions",
            headers=admin_headers,
        )

    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 2
    assert body["items"][1]["is_current"] is True


def test_parameter_endpoints_require_admin(client, _cognito_configured):
    update = client.put(
        "/api/v1/oracle/parameters/risk_appetite",
        json={"value": "aggressive"},
    )
    versions = client.get("/api/v1/oracle/parameters/risk_appetite/versions")
    rollback = client.post(
        "/api/v1/oracle/parameters/risk_appetite/rollback",
        json={"version": 1},
    )

    assert update.status_code == 401
    assert versions.status_code == 401
    assert rollback.status_code == 401


def test_rollback_parameter_persists(client, admin_headers):
    with patch(
        "src.main.get_parameters",
        new=AsyncMock(
            return_value=[
                {
                    "key": "risk_appetite",
                    "value": "aggressive",
                    "read_only": False,
                    "kind": "tunable",
                }
            ]
        ),
    ), patch(
        "src.main.rollback_parameter",
        new=AsyncMock(
            return_value={
                "key": "risk_appetite",
                "value": "balanced",
                "version": 3,
                "read_only": False,
                "kind": "tunable",
            }
        ),
    ) as rollback, patch(
        "src.main.record_parameter_change", new=AsyncMock()
    ) as audit:
        response = client.post(
            "/api/v1/oracle/parameters/risk_appetite/rollback",
            json={"version": 1},
            headers=admin_headers,
        )

    assert response.status_code == 200
    rollback.assert_awaited_once()
    audit.assert_awaited_once()
    assert audit.call_args.kwargs["action"] == "rollback"


def test_rollback_parameter_rejects_scope_key(client, admin_headers):
    with patch(
        "src.main.get_parameters",
        new=AsyncMock(
            return_value=[{"key": "scope_text", "read_only": True, "kind": "scope"}]
        ),
    ), patch("src.main.rollback_parameter", new=AsyncMock()) as rollback:
        response = client.post(
            "/api/v1/oracle/parameters/scope_text/rollback",
            json={"version": 1},
            headers=admin_headers,
        )

    assert response.status_code == 400
    rollback.assert_not_called()
