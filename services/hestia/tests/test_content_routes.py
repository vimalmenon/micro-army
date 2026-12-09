"""Tests for the phased content routes (registered correctly)."""

from src.main import app


def test_phased_routes_registered():
    paths = {r.path for r in app.routes}
    for flow in ("blog", "script"):
        assert f"/{flow}/items" in paths
        assert f"/{flow}/items/{{item_id}}" in paths
        assert f"/{flow}/items/{{item_id}}/advance" in paths
        assert f"/{flow}/items/{{item_id}}/back" in paths
        assert f"/{flow}/items/{{item_id}}/revise" in paths
        assert f"/{flow}/items/{{item_id}}/enhance" in paths
        assert f"/{flow}/topics" in paths
