from fastapi.testclient import TestClient
from pytest import MonkeyPatch

import main
from registry import Upstream


def test_route_unknown_upstream_returns_404(monkeypatch: MonkeyPatch) -> None:
    """Return a 404 when the requested upstream is not registered."""
    monkeypatch.setattr(main.settings, "cognito_user_pool_id", "")
    monkeypatch.setattr(main.settings, "cognito_app_client_id", "")
    monkeypatch.setattr(
        main.app.state,
        "registry",
        {
            "clio": Upstream(
                name="clio", base_url="http://clio.test", auth="none", timeout=10
            )
        },
        raising=False,
    )

    response = TestClient(main.app).get("/v1/unknown-upstream/items")

    assert response.status_code == 404
    assert response.json()["detail"] == "unknown upstream 'unknown-upstream'"
