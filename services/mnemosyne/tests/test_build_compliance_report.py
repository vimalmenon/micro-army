import asyncio
import inspect
from unittest.mock import AsyncMock, patch

import main
import models


def test_build_compliance_report_is_module_level_with_return_annotation():
    signature = inspect.signature(main.build_compliance_report)

    assert main.build_compliance_report.__module__ == "main"
    assert signature.return_annotation is models.ComplianceReport
    assert inspect.iscoroutinefunction(main.build_compliance_report)


def test_build_compliance_report_derives_counts_from_query_items():
    items = [
        {
            "app": "story",
            "id": "S-1",
            "acceptance_criteria": "",
            "parent": None,
        },
        {
            "app": "story",
            "id": "S-2",
            "acceptance_criteria": "",
            "parent": "MAIN",
        },
        {
            "app": "story",
            "id": "MAIN",
            "acceptance_criteria": "Has criteria",
            "parent": None,
            "main_story": True,
        },
    ]
    query = AsyncMock(return_value=items)

    with patch.object(main, "query_items", new=query):
        report = asyncio.run(main.build_compliance_report())

    query.assert_awaited_once_with(main.STORY_APP)
    assert isinstance(report, models.ComplianceReport)
    assert report.missing_acceptance_criteria == 2
    assert report.unparented_stories == 1


def test_build_compliance_report_empty_store_yields_zeroes():
    with patch.object(main, "query_items", new=AsyncMock(return_value=[])):
        report = asyncio.run(main.build_compliance_report())

    assert report == models.ComplianceReport(
        missing_acceptance_criteria=0, unparented_stories=0
    )
    assert report.model_dump() == {
        "missing_acceptance_criteria": 0,
        "unparented_stories": 0,
    }


def test_query_items_uses_app_and_id_key_query():
    captured = []

    class Response:
        status_code = 200

        def json(self):
            return {"items": [{"app": "story", "id": "S-1"}]}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json, headers):
            captured.append({"url": url, "json": json})
            return Response()

    with patch.object(main.httpx, "AsyncClient", return_value=FakeClient()):
        result = asyncio.run(main.query_items("story", id_prefix="S-"))

    assert result == [{"app": "story", "id": "S-1"}]
    assert captured[0]["url"].endswith("/vimal/query")
    query = captured[0]["json"]
    assert "app = :app" in query["key_condition_expression"]
    assert "begins_with(id, :prefix)" in query["key_condition_expression"]
    assert query["expression_attr_values"] == {":app": "story", ":prefix": "S-"}


def test_query_items_raises_on_non_200():
    class Response:
        status_code = 503

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json, headers):
            return Response()

    with patch.object(main.httpx, "AsyncClient", return_value=FakeClient()):
        with __import__("pytest").raises(
            RuntimeError, match="clio query items returned 503"
        ):
            asyncio.run(main.query_items("story"))
