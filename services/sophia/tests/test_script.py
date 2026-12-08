"""Tests for the YouTube script writer endpoints."""

from unittest.mock import AsyncMock, patch

from athena_client import UpstreamError

JOB = {
    "id": "abc",
    "topic": "t",
    "focus_points": [],
    "status": "queued",
    "progress": 0,
    "outline": [],
    "script": None,
    "metadata": None,
    "sources": [],
    "error": None,
}


class TestScriptEndpoints:
    def test_submit(self, client):
        with (
            patch("src.main.create_job", new=AsyncMock(return_value=JOB)),
            patch("src.main.start_job"),
        ):
            resp = client.post("/script/jobs", json={"topic": "t"})
        assert resp.status_code == 200
        assert resp.json()["id"] == "abc"

    def test_list(self, client):
        with patch("src.main.list_jobs", new=AsyncMock(return_value=[])):
            resp = client.get("/script/jobs")
        assert resp.status_code == 200
        assert resp.json() == {"jobs": []}

    def test_get_missing_404(self, client):
        with patch("src.main.get_job", new=AsyncMock(return_value=None)):
            resp = client.get("/script/jobs/nope")
        assert resp.status_code == 404

    def test_regenerate_missing_404(self, client):
        with patch("src.main.get_job", new=AsyncMock(return_value=None)):
            resp = client.post("/script/jobs/nope/regenerate", json={"focus_points": []})
        assert resp.status_code == 404

    def test_topics(self, client):
        with patch("src.main.suggest_topics", new=AsyncMock(return_value=["a", "b"])):
            resp = client.post("/script/topics", json={"niche": "x"})
        assert resp.status_code == 200
        assert resp.json() == {"topics": ["a", "b"]}

    def test_topics_502(self, client):
        with patch("src.main.suggest_topics", new=AsyncMock(side_effect=UpstreamError("boom"))):
            resp = client.post("/script/topics", json={"niche": "x"})
        assert resp.status_code == 502

    def test_delete(self, client):
        with patch("src.main.delete_job", new=AsyncMock(return_value=True)):
            resp = client.delete("/script/jobs/abc")
        assert resp.status_code == 204

    def test_patch(self, client):
        with (
            patch("src.main.get_job", new=AsyncMock(return_value=JOB)),
            patch("src.main.update_job", new=AsyncMock()),
        ):
            resp = client.patch("/script/jobs/abc", json={"script": "new"})
        assert resp.status_code == 200

    def test_revise(self, client):
        with (
            patch("src.main.get_job", new=AsyncMock(return_value={**JOB, "script": "old"})),
            patch("src.main.generate_revision", new=AsyncMock(return_value="revised")),
            patch("src.main.update_job", new=AsyncMock()),
        ):
            resp = client.post("/script/jobs/abc/revise", json={"scope": "narrow"})
        assert resp.status_code == 200

    def test_enhance(self, client):
        with (
            patch("src.main.get_job", new=AsyncMock(return_value={**JOB, "script": "old"})),
            patch("src.main.generate_enhancement", new=AsyncMock(return_value="better")),
            patch("src.main.update_job", new=AsyncMock()),
        ):
            resp = client.post("/script/jobs/abc/enhance", json={"instruction": "punchier"})
        assert resp.status_code == 200

    def test_mark_done(self, client):
        with (
            patch("src.main.get_job", new=AsyncMock(return_value=JOB)),
            patch("src.main.update_job", new=AsyncMock()),
        ):
            resp = client.post("/script/jobs/abc/done")
        assert resp.status_code == 200
