from fastapi.testclient import TestClient


class TestRoutes:
    def test_health(self, client: TestClient):
        response = client.get("/health")

        assert response.status_code == 200
        assert response.json() == {
            "service": "mnemosyne",
            "status": "ok",
            "sqlite_path": response.json()["sqlite_path"],
            "wal_mode": "wal",
            "counts": {
                "issues": 0,
                "comments": 0,
                "history": 0,
                "labels": 0,
            },
        }
        assert response.json()["sqlite_path"].endswith("mnemosyne_test.db")

    def test_metrics(self, client: TestClient):
        response = client.get("/metrics")

        assert response.status_code == 200
