import asyncio
from types import SimpleNamespace

import metrics
import pytest
from starlette.requests import Request
from starlette.responses import Response


def make_request(path, method="GET", **scope_fields):
    return Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": b"",
            "headers": [],
            "server": ("testserver", 80),
            "scheme": "http",
            "root_path": "",
            "http_version": "1.1",
            **scope_fields,
        }
    )


async def unused_app(scope, receive, send):
    raise AssertionError("dispatch should only call call_next")


def histogram_sample(histogram, suffix):
    return next(
        sample.value
        for family in histogram.collect()
        for sample in family.samples
        if sample.name.endswith(suffix)
    )


@pytest.mark.parametrize(
    ("path", "template"),
    [
        ("/items/42", "/items/{item_id}"),
        ("/v1/users/item/7", "/v1/{table}/item/{app}"),
        ("/stories/COM-1/comments", "/stories/{story_id}/comments"),
        ("/metrics", "/metrics"),
    ],
)
def test_route_path_uses_matched_template(path, template):
    request = make_request(path, route=SimpleNamespace(path=template))

    assert metrics._route_path(request) == template


@pytest.mark.parametrize(
    "scope_fields", [{}, {"route": SimpleNamespace()}], ids=["no-route", "no-path"]
)
def test_route_path_falls_back_to_url_path(scope_fields):
    request = make_request("/unmatched/123", **scope_fields)

    assert metrics._route_path(request) == request.url.path == "/unmatched/123"


def test_dispatch_records_success_and_handler_exposes_metrics():
    method, endpoint, status = "POST", "/items/{item_id}", 201
    request = make_request("/items/42", method, route=SimpleNamespace(path=endpoint))
    middleware = metrics.MetricsMiddleware(unused_app)
    response = Response("ok", status_code=status)

    async def call_next(incoming):
        assert incoming is request
        return response

    count = metrics.REQUEST_COUNT.labels(
        method=method, endpoint=endpoint, status=status
    )
    duration = metrics.REQUEST_DURATION.labels(method=method, endpoint=endpoint)
    in_progress = metrics.REQUESTS_IN_PROGRESS.labels(method=method)
    count_before = count._value.get()
    duration_count_before = histogram_sample(duration, "_count")
    duration_sum_before = histogram_sample(duration, "_sum")
    in_progress_before = histogram_sample(in_progress, "_count")

    result = asyncio.run(middleware.dispatch(request, call_next))

    assert result is response
    assert result.status_code == status
    assert count._value.get() == count_before + 1
    assert histogram_sample(duration, "_count") == duration_count_before + 1
    assert histogram_sample(duration, "_sum") >= duration_sum_before
    assert histogram_sample(in_progress, "_count") == in_progress_before + 1

    scrape = asyncio.run(metrics.metrics_handler(make_request("/metrics")))

    assert scrape.status_code == 200
    content_type = scrape.headers["content-type"]
    assert content_type.startswith("text/plain")
    assert "charset=utf-8" in content_type
    body = scrape.body.decode("utf-8")
    for name in (
        "http_requests_total",
        "http_request_duration_seconds",
        "http_requests_in_progress",
        "http_exceptions_total",
    ):
        assert f"# HELP {name} " in body
    assert (
        f'http_requests_total{{endpoint="{endpoint}",method="{method}",status="{status}"}}'
        f" {count_before + 1}" in body.splitlines()
    )


def test_dispatch_records_exception_without_recording_response():
    method, endpoint = "GET", "/items/{item_id}"
    request = make_request("/items/42", method, route=SimpleNamespace(path=endpoint))
    middleware = metrics.MetricsMiddleware(unused_app)

    async def call_next(_request):
        raise RuntimeError("boom")

    exceptions = metrics.EXCEPTIONS_TOTAL.labels(method=method, endpoint=endpoint)
    count = metrics.REQUEST_COUNT.labels(method=method, endpoint=endpoint, status="500")
    duration = metrics.REQUEST_DURATION.labels(method=method, endpoint=endpoint)
    in_progress = metrics.REQUESTS_IN_PROGRESS.labels(method=method)
    exceptions_before = exceptions._value.get()
    count_before = count._value.get()
    duration_before = histogram_sample(duration, "_count")
    in_progress_before = histogram_sample(in_progress, "_count")

    with pytest.raises(RuntimeError, match="boom"):
        asyncio.run(middleware.dispatch(request, call_next))

    assert exceptions._value.get() == exceptions_before + 1
    assert count._value.get() == count_before
    assert histogram_sample(duration, "_count") == duration_before
    assert histogram_sample(in_progress, "_count") == in_progress_before + 1
