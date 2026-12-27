"""Tests for COM-6: Visual review integration in UX designer agent."""

import asyncio
import os
from unittest.mock import AsyncMock, Mock, patch

import pytest
from athena_client import UpstreamError
from designer_agent import (
    VisualReviewError,
    VisualReviewResult,
    interpret_recommendations,
    poll_visual_review,
    visual_review,
)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _set_mnemosyne_api_key():
    """Set a test API key for all tests."""
    os.environ["MNEMOSYNE_API_KEY"] = "test-api-key"
    yield
    if "MNEMOSYNE_API_KEY" in os.environ:
        del os.environ["MNEMOSYNE_API_KEY"]


def make_mock_response(status_code, json_data=None, text=""):
    """Create a mock response object with synchronous .json() method."""
    mock_resp = Mock()
    mock_resp.status_code = status_code
    mock_resp.text = text
    mock_resp.json = Mock(return_value=json_data or {})
    return mock_resp


class TestVisualReviewMethod:
    """Test that visual_review method exists and has correct signature."""

    def test_visual_review_method_exists(self):
        """COM-6: Agent has visual_review method."""
        assert callable(visual_review)

    def test_visual_review_accepts_required_params(self):
        """COM-6: visual_review accepts image_keys, review_type, context."""
        # Should not raise - just verify signature
        import inspect
        sig = inspect.signature(visual_review)
        params = list(sig.parameters.keys())
        assert "image_keys" in params
        assert "review_type" in params
        assert "context" in params

    def test_visual_review_is_async(self):
        """COM-6: visual_review is an async method."""
        assert asyncio.iscoroutinefunction(visual_review)


class TestVisualReviewOnDemand:
    """Test that visual review is on-demand, not automatic."""

    def test_visual_review_not_called_automatically(self):
        """COM-6: Agent doesn't auto-trigger visual reviews."""
        # The visual_review function should only be called when explicitly invoked
        # This test verifies the function exists but isn't called by other methods
        with patch("designer_agent.httpx.AsyncClient") as mock_client:
            # Just verify the function exists and can be called
            assert callable(visual_review)
            # No automatic calls should happen during import or initialization
            mock_client.assert_not_called()


class TestVisualReviewAPICall:
    """Test API call to COM-5 endpoint."""

    def test_visual_review_calls_mnemosyne_endpoint(self):
        """COM-6: Agent calls POST /api/v1/stories/{id}/ux-review."""
        mock_response = make_mock_response(
            202,
            {"review_id": "rev-123", "status": "pending", "story_id": "story-456"}
        )

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        with (
            patch("designer_agent.httpx.AsyncClient", return_value=mock_client),
            patch("designer_agent.settings") as mock_settings,
        ):
            mock_settings.mnemosyne_api_key = "test-key"
            mock_settings.mnemosyne_svc_url = "http://test:8000"
            result = run(visual_review(
                image_keys=["img1", "img2"],
                review_type="comparison",
                context="Compare these two dashboard designs"
            ))

        # Verify the endpoint was called
        mock_client.post.assert_called_once()
        call_args = mock_client.post.call_args
        assert "/api/v1/stories/" in call_args[0][0]
        assert "/ux-review" in call_args[0][0]

    def test_visual_review_returns_review_id(self):
        """COM-6: visual_review returns review_id for polling."""
        mock_response = make_mock_response(
            202,
            {"review_id": "rev-123", "status": "pending", "story_id": "story-456"}
        )

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        with (
            patch("designer_agent.httpx.AsyncClient", return_value=mock_client),
            patch("designer_agent.settings") as mock_settings,
        ):
            mock_settings.mnemosyne_api_key = "test-key"
            mock_settings.mnemosyne_svc_url = "http://test:8000"
            result = run(visual_review(
                image_keys=["img1"],
                review_type="single",
                context="Review this design"
            ))

        assert isinstance(result, VisualReviewResult)
        assert result.review_id == "rev-123"
        assert result.status == "pending"


class TestVisualReviewMultiImage:
    """Test multi-image comparison capability."""

    def test_visual_review_accepts_multiple_images(self):
        """COM-6: Agent can compare multiple images in batch review."""
        mock_response = make_mock_response(
            202,
            {"review_id": "rev-batch", "status": "pending", "image_count": 3}
        )

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        with (
            patch("designer_agent.httpx.AsyncClient", return_value=mock_client),
            patch("designer_agent.settings") as mock_settings,
        ):
            mock_settings.mnemosyne_api_key = "test-key"
            mock_settings.mnemosyne_svc_url = "http://test:8000"
            result = run(visual_review(
                image_keys=["img1", "img2", "img3"],
                review_type="comparison",
                context="Compare these designs"
            ))

        # Verify multiple images were sent
        call_args = mock_client.post.call_args
        payload = call_args[1]["json"]
        assert len(payload["image_keys"]) == 3
        assert result.review_id == "rev-batch"


class TestVisualReviewStructuredFeedback:
    """Test structured JSON feedback."""

    def test_visual_review_returns_structured_result(self):
        """COM-6: Agent provides structured feedback in JSON format."""
        mock_response = make_mock_response(
            202,
            {"review_id": "rev-123", "status": "pending"}
        )

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        with (
            patch("designer_agent.httpx.AsyncClient", return_value=mock_client),
            patch("designer_agent.settings") as mock_settings,
        ):
            mock_settings.mnemosyne_api_key = "test-key"
            mock_settings.mnemosyne_svc_url = "http://test:8000"
            result = run(visual_review(
                image_keys=["img1"],
                review_type="single",
                context="Review"
            ))

        # Result should be a structured object
        assert isinstance(result, VisualReviewResult)
        assert hasattr(result, "review_id")
        assert hasattr(result, "status")
        assert hasattr(result, "to_dict")

        # Should be serializable to dict
        result_dict = result.to_dict()
        assert isinstance(result_dict, dict)
        assert "review_id" in result_dict


class TestVisualReviewNonBlocking:
    """Test non-blocking operation."""

    def test_visual_review_returns_immediately(self):
        """COM-6: Agent continues working after submitting review (non-blocking)."""
        mock_response = make_mock_response(
            202,
            {"review_id": "rev-123", "status": "pending"}
        )

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        with (
            patch("designer_agent.httpx.AsyncClient", return_value=mock_client),
            patch("designer_agent.settings") as mock_settings,
        ):
            mock_settings.mnemosyne_api_key = "test-key"
            mock_settings.mnemosyne_svc_url = "http://test:8000"
            # Should return immediately with pending status
            result = run(visual_review(
                image_keys=["img1"],
                review_type="single",
                context="Review"
            ))

        # Should not wait for completion
        assert result.status == "pending"
        assert result.review_id == "rev-123"


class TestVisualReviewErrorHandling:
    """Test graceful error handling."""

    def test_visual_review_handles_timeout(self):
        """COM-6: Agent handles API timeout gracefully."""
        import httpx
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=httpx.TimeoutException("timeout"))
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        with (
            patch("designer_agent.httpx.AsyncClient", return_value=mock_client),
            patch("designer_agent.settings") as mock_settings,
        ):
            mock_settings.mnemosyne_api_key = "test-key"
            mock_settings.mnemosyne_svc_url = "http://test:8000"
            with pytest.raises(VisualReviewError) as exc_info:
                run(visual_review(
                    image_keys=["img1"],
                    review_type="single",
                    context="Review"
                ))
            assert "timed out" in str(exc_info.value).lower()

    def test_visual_review_handles_network_error(self):
        """COM-6: Agent handles network errors gracefully."""
        import httpx
        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=httpx.ConnectError("connection failed"))
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        with (
            patch("designer_agent.httpx.AsyncClient", return_value=mock_client),
            patch("designer_agent.settings") as mock_settings,
        ):
            mock_settings.mnemosyne_api_key = "test-key"
            mock_settings.mnemosyne_svc_url = "http://test:8000"
            with pytest.raises(VisualReviewError) as exc_info:
                run(visual_review(
                    image_keys=["img1"],
                    review_type="single",
                    context="Review"
                ))
            assert "failed" in str(exc_info.value).lower()

    def test_visual_review_handles_api_error(self):
        """COM-6: Agent handles API error responses gracefully."""
        mock_response = make_mock_response(500, text="Internal server error")

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        with (
            patch("designer_agent.httpx.AsyncClient", return_value=mock_client),
            patch("designer_agent.settings") as mock_settings,
        ):
            mock_settings.mnemosyne_api_key = "test-key"
            mock_settings.mnemosyne_svc_url = "http://test:8000"
            with pytest.raises(VisualReviewError) as exc_info:
                run(visual_review(
                    image_keys=["img1"],
                    review_type="single",
                    context="Review"
                ))
            assert "500" in str(exc_info.value)


class TestPollVisualReview:
    """Test result polling logic."""

    def test_poll_visual_review_exists(self):
        """COM-6: Agent can poll for review results."""
        assert callable(poll_visual_review)

    def test_poll_returns_completed_result(self):
        """COM-6: Polling returns completed review with recommendations."""
        mock_response = make_mock_response(
            200,
            {
                "review_id": "rev-123",
                "status": "completed",
                "recommendations": [
                    {
                        "title": "Improve contrast",
                        "description": "Text contrast is too low",
                        "severity": "high",
                        "action": "Increase text color darkness"
                    }
                ]
            }
        )

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        with (
            patch("designer_agent.httpx.AsyncClient", return_value=mock_client),
            patch("designer_agent.settings") as mock_settings,
        ):
            mock_settings.mnemosyne_api_key = "test-key"
            mock_settings.mnemosyne_svc_url = "http://test:8000"
            result = run(poll_visual_review("story-123", "rev-123"))

        assert result.status == "completed"
        assert len(result.recommendations) == 1


class TestInterpretRecommendations:
    """Test recommendation interpretation."""

    def test_interpret_recommendations_exists(self):
        """COM-6: Agent interprets recommendations into actionable feedback."""
        assert callable(interpret_recommendations)

    def test_interpret_converts_to_actionable_feedback(self):
        """COM-6: Raw API response is converted to actionable feedback."""
        raw_recommendations = [
            {
                "title": "Low contrast",
                "description": "Text is hard to read",
                "severity": "high",
                "component": "Text",
                "standard": "WCAG AA"
            }
        ]

        actionable = interpret_recommendations(raw_recommendations)

        assert isinstance(actionable, list)
        assert len(actionable) == 1
        assert "action" in actionable[0] or "recommendation" in actionable[0]
        assert actionable[0]["severity"] == "high"

    def test_interpret_handles_empty_recommendations(self):
        """COM-6: Empty recommendations return empty list."""
        actionable = interpret_recommendations([])
        assert actionable == []

    def test_interpret_handles_missing_fields(self):
        """COM-6: Missing fields are handled gracefully."""
        raw = [{"title": "Issue"}]  # Missing other fields
        actionable = interpret_recommendations(raw)
        assert len(actionable) == 1
        # Should have defaults for missing fields
        assert "severity" in actionable[0]


class TestAgentResponsibilities:
    """Test that agent responsibilities are updated."""

    def test_ux_designer_has_visual_review_responsibility(self):
        """COM-6: Agent responsibilities include visual review capability."""
        from agent_objectives import ROLE_CATALOG

        ux_designer = ROLE_CATALOG.get("ux-designer")
        assert ux_designer is not None

        responsibilities = ux_designer.get("responsibilities", ())
        # Should mention visual review or vision model
        responsibilities_text = " ".join(responsibilities).lower()
        assert "visual" in responsibilities_text or "review" in responsibilities_text or "vision" in responsibilities_text
