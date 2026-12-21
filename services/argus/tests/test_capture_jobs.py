import asyncio
from unittest.mock import AsyncMock, MagicMock

import capture_jobs
import config
import httpx
import pytest

SOURCE = "https://example.com"
ARGUS_URL = "http://argus.microservices.svc.cluster.local:8000"
IMAGE = "ghcr.io/vimalmenon/micro-army/capture:abc1234"
API_URL = "https://k8s.example.com"
JOBS_PATH = "/apis/batch/v1/namespaces/test-ns/jobs"
JOB_PATH = f"{JOBS_PATH}/capture-shot1"


def test_build_capture_job(monkeypatch):
    monkeypatch.setattr(capture_jobs.settings, "capture_image", IMAGE)
    monkeypatch.setattr(capture_jobs.settings, "capture_active_deadline_seconds", 600)
    monkeypatch.setattr(capture_jobs.settings, "capture_namespace", "microservices")
    monkeypatch.setattr(capture_jobs.settings, "argus_svc_url", ARGUS_URL)
    job = capture_jobs.build_capture_job(
        " shot1 ",
        f" {SOURCE} ",
        scene="admin",
        website="complete-automate",
        viewport="desktop",
    )
    labels = {"app": "capture", "screenshot": "shot1"}
    assert job == {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": "capture-shot1",
            "namespace": "microservices",
            "labels": labels,
        },
        "spec": {
            "backoffLimit": 0,
            "activeDeadlineSeconds": 600,
            "ttlSecondsAfterFinished": 600,
            "template": {
                "metadata": {"labels": labels},
                "spec": {
                    "restartPolicy": "Never",
                    "containers": [
                        {
                            "name": "capture",
                            "image": IMAGE,
                            "args": [
                                "--screenshot-id",
                                "shot1",
                                "--url",
                                SOURCE,
                                "--argus-url",
                                ARGUS_URL,
                                "--scene",
                                "admin",
                                "--website",
                                "complete-automate",
                                "--viewport",
                                "desktop",
                                "--scope",
                                "",
                            ],
                            "env": [
                                {"name": "ARGUS_SVC_URL", "value": ARGUS_URL},
                                {"name": "PYTHONUNBUFFERED", "value": "1"},
                            ],
                            "resources": {
                                "requests": {"memory": "256Mi"},
                                "limits": {"memory": "1Gi"},
                            },
                        }
                    ],
                },
            },
        },
    }


def test_capture_deadline_setting(monkeypatch):
    monkeypatch.delenv("CAPTURE_ACTIVE_DEADLINE_SECONDS", raising=False)
    assert config.Settings().capture_active_deadline_seconds == 600

    monkeypatch.setenv("CAPTURE_ACTIVE_DEADLINE_SECONDS", "900")
    assert config.Settings().capture_active_deadline_seconds == 900


def test_build_capture_job_uses_configured_deadline(monkeypatch):
    monkeypatch.setattr(capture_jobs.settings, "capture_active_deadline_seconds", 750)

    job = capture_jobs.build_capture_job("shot1", SOURCE)

    assert job["spec"]["activeDeadlineSeconds"] == 750


@pytest.mark.parametrize(
    ("shot_id", "url", "field"),
    [
        ("", SOURCE, "screenshot_id"),
        (" \t", SOURCE, "screenshot_id"),
        ("shot1", "", "url"),
        ("shot1", " \t", "url"),
    ],
)
def test_build_capture_job_rejects_empty_inputs(shot_id, url, field):
    with pytest.raises(ValueError, match=field):
        capture_jobs.build_capture_job(shot_id, url)


class FakeClient:
    def __init__(self):
        self.calls = []

    async def create_job(self, job):
        self.calls.append(("create", job))
        return job

    async def get_job(self, name):
        self.calls.append(("get", name))
        return {"status": {"active": 1}}

    async def delete_job(self, name):
        self.calls.append(("delete", name))
        return True


def test_capture_job_wrappers():
    client = FakeClient()
    created = asyncio.run(
        capture_jobs.create_capture_job("shot1", SOURCE, client=client)
    )
    assert created["metadata"]["name"] == "capture-shot1"
    assert created["metadata"]["labels"] == {"app": "capture", "screenshot": "shot1"}
    assert created["spec"]["template"]["spec"]["containers"][0]["resources"] == {
        "requests": {"memory": "256Mi"},
        "limits": {"memory": "1Gi"},
    }
    job = asyncio.run(capture_jobs.get_capture_job("shot1", client=client))
    assert capture_jobs.parse_capture_job_status(job)["state"] == "running"
    assert asyncio.run(capture_jobs.delete_capture_job("shot1", client=client)) is True
    assert client.calls == [
        ("create", created),
        ("get", "capture-shot1"),
        ("delete", "capture-shot1"),
    ]


@pytest.mark.parametrize(
    ("job", "state", "error", "counts"),
    [
        ({}, "pending", None, (0, 0, 0)),
        ({"status": {"active": "1"}}, "running", None, (1, 0, 0)),
        ({"status": {"succeeded": 1}}, "succeeded", None, (0, 1, 0)),
        (
            {"status": {"conditions": [{"type": "Complete", "status": "True"}]}},
            "succeeded",
            None,
            (0, 0, 0),
        ),
        (
            {
                "status": {
                    "failed": 1,
                    "succeeded": 1,
                    "conditions": [
                        {"type": "Failed", "status": "True", "message": "Error"},
                    ],
                }
            },
            "failed",
            "Error",
            (0, 1, 1),
        ),
        (
            {
                "status": {
                    "conditions": [
                        None,
                        {
                            "type": "Failed",
                            "status": "True",
                            "reason": "DeadlineExceeded",
                        },
                    ]
                }
            },
            "failed",
            "DeadlineExceeded",
            (0, 0, 0),
        ),
        (
            {
                "status": {
                    "failed": 1,
                    "conditions": [{"type": "Failed", "status": "True"}],
                }
            },
            "failed",
            "job failed (1)",
            (0, 0, 1),
        ),
        (
            {"status": {"active": "bad", "failed": 1, "conditions": {}}},
            "pending",
            None,
            (0, 0, 1),
        ),
        (None, "missing", None, (0, 0, 0)),
    ],
)
def test_parse_capture_job_status(job, state, error, counts):
    active, succeeded, failed = counts
    assert capture_jobs.parse_capture_job_status(job) == {
        "state": state,
        "error": error,
        "active": active,
        "succeeded": succeeded,
        "failed": failed,
    }


@pytest.mark.parametrize(
    ("operation", "method", "path", "status", "payload", "expected"),
    [
        ("create_job", "POST", JOBS_PATH, 201, {"kind": "Job"}, {"kind": "Job"}),
        (
            "create_job",
            "POST",
            JOBS_PATH,
            409,
            {"message": "Already exists"},
            "409 Already exists",
        ),
        ("get_job", "GET", JOB_PATH, 200, {"status": {}}, {"status": {}}),
        ("get_job", "GET", JOB_PATH, 404, {}, None),
        ("get_job", "GET", JOB_PATH, 500, None, "get capture job failed: 500"),
        ("delete_job", "DELETE", JOB_PATH, 200, {}, True),
        ("delete_job", "DELETE", JOB_PATH, 404, {}, False),
        (
            "delete_job",
            "DELETE",
            JOB_PATH,
            403,
            {"message": "Forbidden"},
            "403 Forbidden",
        ),
    ],
)
def test_kubernetes_http(
    monkeypatch, tmp_path, operation, method, path, status, payload, expected
):
    token = tmp_path / "token"
    token.write_text(" fake-token\n")
    ca_path = tmp_path / "ca.crt"
    factory = MagicMock()
    request = AsyncMock(
        return_value=(
            httpx.Response(status, json=payload)
            if payload is not None
            else httpx.Response(status, text="not JSON")
        )
    )
    factory.return_value.__aenter__.return_value.request = request
    monkeypatch.setattr(capture_jobs.httpx, "AsyncClient", factory)
    client = capture_jobs.CaptureJobKubernetesClient(
        base_url=f"{API_URL}/", namespace="test-ns", token_path=token, ca_path=ca_path
    )
    body = {"kind": "Job"} if method == "POST" else None
    argument = body if method == "POST" else "capture-shot1"
    if isinstance(expected, str):
        with pytest.raises(capture_jobs.CaptureJobError, match=expected):
            asyncio.run(getattr(client, operation)(argument))
    else:
        assert asyncio.run(getattr(client, operation)(argument)) == expected
    factory.assert_called_once_with(verify=True, timeout=15.0)
    request.assert_awaited_once_with(
        method,
        API_URL + path,
        json=body,
        headers={
            "Authorization": "Bearer fake-token",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )


@pytest.mark.parametrize("token_contents", [None, " \n"])
def test_kubernetes_token_unavailable(tmp_path, token_contents):
    token = tmp_path / "token"
    if token_contents is not None:
        token.write_text(token_contents)
    client = capture_jobs.CaptureJobKubernetesClient(token_path=token)
    with pytest.raises(
        capture_jobs.CaptureJobError,
        match="Kubernetes service account token unavailable",
    ):
        asyncio.run(client.get_job("capture-shot1"))


def test_delete_capture_job_rejects_invalid_job_path(monkeypatch):
    client = capture_jobs.CaptureJobKubernetesClient()
    request = AsyncMock()
    monkeypatch.setattr(client, "_request", request)
    with pytest.raises(ValueError, match="invalid Kubernetes job name"):
        asyncio.run(capture_jobs.delete_capture_job("shot/other", client=client))
    request.assert_not_awaited()
