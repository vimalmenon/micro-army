"""Tests for the /anomalies route (registered)."""

from src.main import app


def test_anomalies_route_registered():
    paths = {r.path for r in app.routes}
    assert "/anomalies" in paths
