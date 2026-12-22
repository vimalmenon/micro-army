import os
import re
from pathlib import Path

import httpx
from config import settings
from viewports import expand_viewport_matrix, website_for_profile

CAPTURE_NAMESPACE = settings.capture_namespace
CAPTURE_JOB_PREFIX = "capture-"
CAPTURE_LABEL_APP = "capture"


class CaptureJobError(RuntimeError):
    pass


def capture_job_name(screenshot_id: str) -> str:
    if not isinstance(screenshot_id, str) or not screenshot_id.strip():
        raise ValueError("screenshot_id must be non-empty")
    return f"{CAPTURE_JOB_PREFIX}{screenshot_id.strip()}"


def build_capture_job(
    screenshot_id: str,
    url: str,
    *,
    scene: str = "",
    website: str = "",
    viewport: str = "",
    scope: str = "",
    viewport_width: int | None = None,
    viewport_height: int | None = None,
    image: str | None = None,
    argus_url: str | None = None,
    namespace: str | None = None,
) -> dict:
    name = capture_job_name(screenshot_id)
    if not isinstance(url, str) or not url.strip():
        raise ValueError("url must be non-empty")
    screenshot_id = screenshot_id.strip()
    argus_url = argus_url or settings.argus_svc_url
    labels = {"app": CAPTURE_LABEL_APP, "screenshot": screenshot_id}
    args = [
        "--screenshot-id",
        screenshot_id,
        "--url",
        url.strip(),
        "--argus-url",
        argus_url,
        "--scene",
        scene,
        "--website",
        website,
        "--viewport",
        viewport,
        "--scope",
        scope,
    ]
    if viewport_width is not None or viewport_height is not None:
        if viewport_width is None or viewport_height is None:
            raise ValueError(
                "viewport_width and viewport_height must be provided together"
            )
        args.extend(
            [
                "--viewport-width",
                str(int(viewport_width)),
                "--viewport-height",
                str(int(viewport_height)),
            ]
        )
    container = {
        "name": CAPTURE_LABEL_APP,
        "image": image or settings.capture_image,
        "args": args,
        "env": [
            {"name": "ARGUS_SVC_URL", "value": argus_url},
            {"name": "PYTHONUNBUFFERED", "value": "1"},
        ],
        "resources": {"requests": {"memory": "256Mi"}, "limits": {"memory": "1Gi"}},
    }
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": name,
            "namespace": namespace or settings.capture_namespace,
            "labels": labels,
        },
        "spec": {
            "backoffLimit": 0,
            "activeDeadlineSeconds": settings.capture_active_deadline_seconds,
            "ttlSecondsAfterFinished": 600,
            "template": {
                "metadata": {"labels": labels},
                "spec": {"restartPolicy": "Never", "containers": [container]},
            },
        },
    }


class CaptureJobKubernetesClient:
    def __init__(self, base_url=None, namespace=None, token_path=None, ca_path=None):
        self.base_url = (base_url or settings.kubernetes_api).rstrip("/")
        self.namespace = namespace or settings.capture_namespace
        self.token_path = token_path or settings.kubernetes_token_path
        self.ca_path = ca_path or settings.kubernetes_ca_path
        self._jobs_path = f"/apis/batch/v1/namespaces/{self.namespace}/jobs"

    def _job_path(self, name: str) -> str:
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", name):
            raise ValueError("invalid Kubernetes job name")
        return f"{self._jobs_path}/{name}"

    def _headers(self) -> dict[str, str]:
        try:
            token = Path(self.token_path).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError) as exc:
            raise CaptureJobError(
                "Kubernetes service account token unavailable"
            ) from exc
        if not token:
            raise CaptureJobError("Kubernetes service account token unavailable")
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    async def _request(self, method, path, json_body=None) -> tuple[int, dict]:
        headers = self._headers()
        verify = str(self.ca_path) if os.path.exists(self.ca_path) else True
        async with httpx.AsyncClient(verify=verify, timeout=15.0) as client:
            response = await client.request(
                method, self.base_url + path, json=json_body, headers=headers
            )
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        return response.status_code, payload if isinstance(payload, dict) else {}

    async def create_job(self, job: dict) -> dict:
        status, payload = await self._request("POST", self._jobs_path, json_body=job)
        if 200 <= status < 300:
            return payload
        raise CaptureJobError(
            f"create capture job failed: {status} {payload.get('message', '')}".strip()
        )

    async def get_job(self, name: str) -> dict | None:
        status, payload = await self._request("GET", self._job_path(name))
        if status == 404:
            return None
        if 200 <= status < 300:
            return payload
        raise CaptureJobError(
            f"get capture job failed: {status} {payload.get('message', '')}".strip()
        )

    async def delete_job(self, name: str) -> bool:
        status, payload = await self._request("DELETE", self._job_path(name))
        if status == 404:
            return False
        if 200 <= status < 300:
            return True
        raise CaptureJobError(
            f"delete capture job failed: {status} {payload.get('message', '')}".strip()
        )


async def create_capture_job(
    screenshot_id: str,
    url: str,
    *,
    scene: str = "",
    website: str = "",
    viewport: str = "",
    scope: str = "",
    viewport_width: int | None = None,
    viewport_height: int | None = None,
    image: str | None = None,
    argus_url: str | None = None,
    client: CaptureJobKubernetesClient | None = None,
) -> dict:
    job = build_capture_job(
        screenshot_id,
        url,
        scene=scene,
        website=website,
        viewport=viewport,
        scope=scope,
        viewport_width=viewport_width,
        viewport_height=viewport_height,
        image=image,
        argus_url=argus_url,
    )
    return await (client or CaptureJobKubernetesClient()).create_job(job)


def build_matrix_capture_jobs(
    screenshot_ids: dict[str, str],
    url: str,
    profile: str,
    *,
    scene: str = "",
    website: str = "",
    scope: str = "",
    image: str | None = None,
    argus_url: str | None = None,
    namespace: str | None = None,
    profile_viewports: object = None,
) -> list[dict]:
    """Build one Kubernetes Job per viewport in the profile matrix.

    `screenshot_ids` maps viewport name -> screenshot id so every job has a
    unique Kubernetes name and carries the exact viewport dimensions.
    """
    matrix = expand_viewport_matrix(profile, overrides=profile_viewports)
    target_website = website or website_for_profile(profile)
    jobs = []
    for spec in matrix:
        screenshot_id = screenshot_ids.get(spec["name"])
        if not screenshot_id:
            raise ValueError(f"screenshot_id required for viewport '{spec['name']}'")
        jobs.append(
            build_capture_job(
                screenshot_id,
                url,
                scene=scene,
                website=target_website,
                viewport=spec["name"],
                scope=scope,
                viewport_width=spec["width"],
                viewport_height=spec["height"],
                image=image,
                argus_url=argus_url,
                namespace=namespace,
            )
        )
    return jobs


async def get_capture_job(
    screenshot_id: str, *, client: CaptureJobKubernetesClient | None = None
) -> dict | None:
    return await (client or CaptureJobKubernetesClient()).get_job(
        capture_job_name(screenshot_id)
    )


async def delete_capture_job(
    screenshot_id: str, *, client: CaptureJobKubernetesClient | None = None
) -> bool:
    return await (client or CaptureJobKubernetesClient()).delete_job(
        capture_job_name(screenshot_id)
    )


def _count(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return 0


def parse_capture_job_status(job: dict | None) -> dict:
    status = job.get("status") if job is not None else None
    if not isinstance(status, dict):
        status = {}
    active = _count(status.get("active"))
    succeeded = _count(status.get("succeeded"))
    failed = _count(status.get("failed"))
    conditions = status.get("conditions")
    true_conditions = (
        {
            condition.get("type"): condition
            for condition in conditions
            if isinstance(condition, dict)
            and condition.get("status") == "True"
            and condition.get("type") in ("Failed", "Complete")
        }
        if isinstance(conditions, list)
        else {}
    )
    error = None
    if job is None:
        state = "missing"
    elif condition := true_conditions.get("Failed"):
        state = "failed"
        error = str(
            condition.get("message")
            or condition.get("reason")
            or f"job failed ({failed})"
        )
    elif succeeded > 0 or "Complete" in true_conditions:
        state = "succeeded"
    elif active > 0:
        state = "running"
    else:
        state = "pending"
    return {
        "state": state,
        "error": error,
        "active": active,
        "succeeded": succeeded,
        "failed": failed,
    }
