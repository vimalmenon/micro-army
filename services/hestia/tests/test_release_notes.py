import asyncio
from unittest.mock import patch

from release_notes import get_release_notes


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeClient:
    def __init__(self, payloads=None, error=None):
        self.payloads = payloads or {}
        self.error = error
        self.urls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        return None

    async def get(self, url, headers):
        self.urls.append(url)
        if self.error:
            raise self.error

        repo = url.split("/repos/vimalmenon/", 1)[1].split("/", 1)[0]
        return FakeResponse(self.payloads[repo])


def test_release_notes_filters_unmerged_and_sorts_descending():
    client = FakeClient(
        payloads={
            "micro-army": [
                {
                    "number": 1,
                    "title": "Older merged change",
                    "merged_at": "2026-12-01T10:00:00Z",
                    "html_url": "https://github.com/vimalmenon/micro-army/pull/1",
                },
                {
                    "number": 2,
                    "title": "Closed without merge",
                    "merged_at": None,
                    "html_url": "https://github.com/vimalmenon/micro-army/pull/2",
                },
            ],
            "web": [
                {
                    "number": 3,
                    "title": "Newer merged change",
                    "merged_at": "2026-12-08T10:00:00Z",
                    "html_url": "https://github.com/vimalmenon/web/pull/3",
                },
                {
                    "number": 4,
                    "title": "Rejected change",
                    "merged_at": None,
                    "html_url": "https://github.com/vimalmenon/web/pull/4",
                },
            ],
            "homelab-army": [],
        }
    )

    with patch("release_notes.httpx.AsyncClient", return_value=client):
        result = asyncio.run(get_release_notes())

    assert [release["number"] for release in result] == [3, 1]
    assert all(release["merged_at"] is not None for release in result)


def test_release_notes_fails_soft_when_every_repo_request_fails():
    client = FakeClient(error=RuntimeError("GitHub unavailable"))

    with patch("release_notes.httpx.AsyncClient", return_value=client):
        result = asyncio.run(get_release_notes())

    assert result == []
