"""Tests for FastAPI routes — health, submit (rate-limited), subscribe/unsubscribe."""

from fastapi import status


class TestHealth:
    def test_returns_ok(self, client):
        resp = client.get("/health")
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json() == {"status": "ok", "service": "angelos"}


class TestSubmitMessage:
    def test_submits_successfully(self, client, mock_dynamo_svc):
        mock_post, _, _, _ = mock_dynamo_svc
        body = {
            "name": "Alice",
            "email": "alice@example.com",
            "subject": "Hello",
            "message": "This is a test message",
        }
        resp = client.post("/messages", json=body)
        assert resp.status_code == status.HTTP_201_CREATED
        data = resp.json()
        assert data["status"] == "submitted"
        assert len(data["id"]) == 36  # UUID4 length

        # Verify the HTTP call was made to dynamo-svc
        mock_post.assert_called_once()
        call_url = mock_post.call_args[0][0]
        call_json = mock_post.call_args[1]["json"]
        assert "vimal/item" in call_url
        assert call_json["app"] == "CA#ContactSubmission"
        assert call_json["name"] == "Alice"
        assert call_json["email"] == "alice@example.com"

    def test_dynamo_svc_error(self, client, mock_dynamo_svc):
        mock_post, _, _, _ = mock_dynamo_svc
        mock_post.return_value.status_code = 500
        mock_post.return_value.text = "Internal Server Error"

        resp = client.post(
            "/messages",
            json={
                "name": "Bob",
                "email": "bob@test.com",
                "subject": "Fail",
                "message": "Should 502",
            },
        )
        assert resp.status_code == 502
        assert "Failed to store message" in resp.json()["detail"]

    def test_invalid_email(self, client):
        resp = client.post(
            "/messages",
            json={
                "name": "Bad",
                "email": "not-an-email",
                "subject": "Test",
                "message": "Body",
            },
        )
        assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_missing_fields(self, client):
        resp = client.post("/messages", json={"name": "Incomplete"})
        assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_empty_body(self, client):
        resp = client.post("/messages", json={})
        assert resp.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_rate_limited(self, client, mock_dynamo_svc, monkeypatch):
        monkeypatch.setattr("main.settings.contact_rate_max", 2)
        body = {
            "name": "Alice",
            "email": "alice@example.com",
            "subject": "Hello",
            "message": "Spam?",
        }
        assert client.post("/messages", json=body).status_code == 201
        assert client.post("/messages", json=body).status_code == 201
        resp = client.post("/messages", json=body)
        assert resp.status_code == status.HTTP_429_TOO_MANY_REQUESTS


class TestSubscribeProxy:
    def test_subscribe_new(self, client, mock_dynamo_svc):
        mock_post, mock_get, _, _ = mock_dynamo_svc
        # No existing subscriber (GET returns 404)
        mock_get.return_value.status_code = 404
        # Successful store (POST returns 201)
        mock_post.return_value.status_code = 201
        mock_post.return_value.json = lambda: {
            "email": "test@example.com",
            "name": "Test",
            "silenced": False,
            "subscribed_at": "2026-06-10T23:00:00",
            "silenced_at": None,
        }

        resp = client.post("/subscribe", json={"email": "test@example.com", "name": "Test"})
        assert resp.status_code == 201
        data = resp.json()
        assert data["email"] == "test@example.com"
        assert data["silenced"] is False


class TestUnsubscribeProxy:
    def test_unsubscribe(self, client, mock_dynamo_svc):
        mock_post, _, _, _ = mock_dynamo_svc
        # Angelos proxies POST /unsubscribe → Iris POST /unsubscribe
        mock_post.return_value.status_code = 200
        mock_post.return_value.json = lambda: {
            "email": "test@example.com",
            "name": "Test",
            "silenced": True,
            "subscribed_at": "2026-01-01T00:00:00",
            "silenced_at": "2026-06-10T23:00:00",
        }

        resp = client.post("/unsubscribe", json={"email": "test@example.com"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["silenced"] is True

    def test_unsubscribe_not_found(self, client, mock_dynamo_svc):
        mock_post, _, _, _ = mock_dynamo_svc
        # Iris returns 404 for unknown email
        mock_post.return_value.status_code = 404
        mock_post.return_value.json = lambda: {"detail": "Subscriber not found"}

        resp = client.post("/unsubscribe", json={"email": "nonexistent@example.com"})
        assert resp.status_code == 404
