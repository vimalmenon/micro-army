"""Tests for the notifications facade service."""

import pytest
from httpx import AsyncClient, ASGITransport
from unittest.mock import AsyncMock, patch

from src.main import app


@pytest.fixture
async def client():
    """Create a test client with lifespan context."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # Manually set up the http_client since lifespan may not trigger in tests
        import httpx
        app.state.http_client = httpx.AsyncClient(timeout=10.0)
        yield ac
        await app.state.http_client.aclose()


@pytest.mark.asyncio
async def test_health(client):
    """Test health endpoint."""
    response = await client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["service"] == "notifications"
    assert data["status"] == "healthy"


@pytest.mark.asyncio
async def test_notify_telegram_success(client):
    """Test successful Telegram notification."""
    with patch("src.main._send_telegram", new_callable=AsyncMock) as mock_send:
        mock_send.return_value = True
        response = await client.post(
            "/notify",
            json={"channel": "telegram", "template": "Test message"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["sent"] == 1
        assert data["failed"] == 0
        assert data["channel"] == "telegram"
        mock_send.assert_called_once()


@pytest.mark.asyncio
async def test_notify_telegram_failure(client):
    """Test failed Telegram notification."""
    with patch("src.main._send_telegram", new_callable=AsyncMock) as mock_send:
        mock_send.return_value = False
        response = await client.post(
            "/notify",
            json={"channel": "telegram", "template": "Test message"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["sent"] == 0
        assert data["failed"] == 1
        assert data["channel"] == "telegram"


@pytest.mark.asyncio
async def test_notify_email_success(client):
    """Test successful email notification."""
    with patch("src.main._send_email", new_callable=AsyncMock) as mock_send:
        mock_send.return_value = 2
        response = await client.post(
            "/notify",
            json={
                "channel": "email",
                "template": "Test email",
                "recipients": ["user1@example.com", "user2@example.com"],
                "subject": "Test Subject",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["sent"] == 2
        assert data["failed"] == 0
        assert data["channel"] == "email"
        mock_send.assert_called_once()


@pytest.mark.asyncio
async def test_notify_email_partial_failure(client):
    """Test partial email notification failure."""
    with patch("src.main._send_email", new_callable=AsyncMock) as mock_send:
        mock_send.return_value = 1
        response = await client.post(
            "/notify",
            json={
                "channel": "email",
                "template": "Test email",
                "recipients": ["user1@example.com", "user2@example.com"],
                "subject": "Test Subject",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["sent"] == 1
        assert data["failed"] == 1
        assert data["channel"] == "email"


@pytest.mark.asyncio
async def test_notify_email_missing_recipients(client):
    """Test email notification without recipients."""
    with patch("src.main._send_email", new_callable=AsyncMock) as mock_send:
        mock_send.return_value = 0
        response = await client.post(
            "/notify",
            json={
                "channel": "email",
                "template": "Test email",
                "subject": "Test Subject",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["sent"] == 0
        assert data["failed"] == 0


@pytest.mark.asyncio
async def test_notify_unknown_channel(client):
    """Test notification with unknown channel."""
    response = await client.post(
        "/notify",
        json={"channel": "sms", "template": "Test message"},
    )
    assert response.status_code == 400
    data = response.json()
    assert "Unknown channel" in data["detail"]


@pytest.mark.asyncio
async def test_send_telegram_integration(client):
    """Test actual Telegram sending logic with mocked HTTP client."""
    mock_http_client = AsyncMock()
    mock_response = AsyncMock()
    mock_response.status_code = 200
    mock_http_client.post.return_value = mock_response

    from src.main import _send_telegram

    result = await _send_telegram(mock_http_client, "Test message")
    assert result is True
    mock_http_client.post.assert_called_once()


@pytest.mark.asyncio
async def test_send_telegram_failure_integration(client):
    """Test Telegram sending failure with mocked HTTP client."""
    mock_http_client = AsyncMock()
    mock_response = AsyncMock()
    mock_response.status_code = 500
    mock_response.text = "Internal error"
    mock_http_client.post.return_value = mock_response

    from src.main import _send_telegram

    result = await _send_telegram(mock_http_client, "Test message")
    assert result is False


@pytest.mark.asyncio
async def test_send_email_integration(client):
    """Test actual email sending logic with mocked HTTP client."""
    mock_http_client = AsyncMock()
    mock_response = AsyncMock()
    mock_response.status_code = 200
    mock_http_client.post.return_value = mock_response

    from src.main import _send_email

    sent = await _send_email(
        mock_http_client,
        "Test email",
        ["user@example.com"],
        "Test Subject",
    )
    assert sent == 1
    mock_http_client.post.assert_called_once()


@pytest.mark.asyncio
async def test_send_email_multiple_recipients(client):
    """Test email sending to multiple recipients."""
    mock_http_client = AsyncMock()
    mock_response = AsyncMock()
    mock_response.status_code = 200
    mock_http_client.post.return_value = mock_response

    from src.main import _send_email

    sent = await _send_email(
        mock_http_client,
        "Test email",
        ["user1@example.com", "user2@example.com", "user3@example.com"],
        "Test Subject",
    )
    assert sent == 3
    assert mock_http_client.post.call_count == 3


@pytest.mark.asyncio
async def test_send_email_missing_subject(client):
    """Test email sending without subject."""
    mock_http_client = AsyncMock()

    from src.main import _send_email

    sent = await _send_email(
        mock_http_client,
        "Test email",
        ["user@example.com"],
        None,
    )
    assert sent == 0
    mock_http_client.post.assert_not_called()
