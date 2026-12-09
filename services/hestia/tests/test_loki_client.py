"""Tests for the Loki client."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from athena_client import UpstreamError
from loki_client import query_logs


class TestQueryLogs:
    def test_query_logs_flattens_values(self):
        payload = {
            "data": {
                "result": [
                    {
                        "stream": {"namespace": "microservices", "app": "athena"},
                        "values": [
                            ["1710000000000000000", "line one"],
                            ["1710000001000000000", "line two"],
                        ],
                    },
                    {
                        "stream": {"namespace": "microservices", "app": "pythia"},
                        "values": [["1710000002000000000", "line three"]],
                    },
                ]
            }
        }
        with patch("loki_client.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = payload
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(return_value=mock_resp)

            result = asyncio.run(query_logs('{namespace="microservices"}', limit=10))

        assert result == ["line one", "line two", "line three"]

    def test_query_logs_empty_result_returns_empty_list(self):
        payload = {"data": {"result": []}}
        with patch("loki_client.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = payload
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(return_value=mock_resp)

            result = asyncio.run(query_logs('{namespace="microservices"}', limit=10))

        assert result == []

    def test_query_logs_non_200_raises_upstream_error(self):
        with patch("loki_client.httpx.AsyncClient") as mock_http:
            mock_resp = MagicMock()
            mock_resp.status_code = 500
            mock_http.return_value.__aenter__.return_value.get = AsyncMock(return_value=mock_resp)

            with pytest.raises(UpstreamError):
                asyncio.run(query_logs('{namespace="microservices"}', limit=10))
