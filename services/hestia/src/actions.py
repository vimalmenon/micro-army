"""Runnable Kubernetes actions with Clio audit logging."""

import json
import logging
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

import httpx
from shared.correlation import correlation_headers

from athena_client import UpstreamError
from cluster_nodes import _build_headers, _build_ssl_context
from config import settings

logger = logging.getLogger(__name__)

SUPPORTED_ACTIONS = ["restart_deployment", "delete_pod"]
KUBERNETES_API = "https://kubernetes.default.svc"
NAMESPACE = "microservices"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _request(
    method: str,
    url: str,
    headers: dict[str, str],
    data: bytes | None = None,
) -> tuple[int, str]:
    """Make an in-cluster Kubernetes API request."""
    request = urllib.request.Request(url, headers=headers, method=method, data=data)

    def send() -> tuple[int, str]:
        try:
            with urllib.request.urlopen(
                request,
                context=_build_ssl_context(),
                timeout=10,
            ) as response:
                return response.status, str(getattr(response, "reason", ""))
        except urllib.error.HTTPError as exc:
            return exc.code, str(exc.reason)
        except urllib.error.URLError as exc:
            return 0, str(exc.reason)

    import asyncio

    return await asyncio.to_thread(send)


async def execute_action(action_type: str, target: str) -> dict:
    """Execute one supported Kubernetes action."""
    if action_type not in SUPPORTED_ACTIONS:
        return {"success": False, "message": f"unsupported action type: {action_type}"}
    if not isinstance(target, str) or not target.strip():
        return {"success": False, "message": "target must be a non-empty string"}

    headers = _build_headers() or {}

    if action_type == "restart_deployment":
        url = (
            f"{KUBERNETES_API}/apis/apps/v1/namespaces/{NAMESPACE}/"
            f"deployments/{target}"
        )
        body = json.dumps(
            {
                "spec": {
                    "template": {
                        "metadata": {
                            "annotations": {
                                "kubectl.kubernetes.io/restartedAt": _now()
                            }
                        }
                    }
                }
            }
        ).encode()
        headers = {**headers, "Content-Type": "application/merge-patch+json"}
        success_message = f"restarted deployment {target}"
    else:
        url = f"{KUBERNETES_API}/api/v1/namespaces/{NAMESPACE}/pods/{target}"
        body = None
        success_message = f"deleted pod {target}"

    try:
        status, reason = await _request(
            "PATCH" if action_type == "restart_deployment" else "DELETE",
            url,
            headers,
            body,
        )
    except Exception:  # noqa: BLE001 — report the failure, never crash the endpoint
        logger.exception("Kubernetes action failed: %s %s", action_type, target)
        return {"success": False, "message": "Kubernetes API request failed"}

    if 200 <= status < 300:
        return {"success": True, "message": success_message}
    return {"success": False, "message": f"{status} {reason}"}


async def log_action(
    action_type: str,
    target: str,
    result: dict,
    actor: str = "admin",
) -> dict:
    """Persist an action execution result in Clio."""
    item = {
        "app": "actions",
        "id": uuid.uuid4().hex[:12],
        "action_type": action_type,
        "target": target,
        "success": result["success"],
        "message": result["message"],
        "actor": actor,
        "created_at": _now(),
    }
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/item"

    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(url, json=item, headers=correlation_headers())

    if response.status_code != 200:
        logger.error("clio put action log returned %s: %s", response.status_code, response.text[:300])
        raise UpstreamError(f"clio put action log returned {response.status_code}")
    return response.json().get("item", item)


async def list_action_log() -> list[dict]:
    """Return action audit entries, newest first."""
    url = f"{settings.clio_svc_url.rstrip('/')}/vimal/scan"

    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            url,
            json={
                "filter_expression": "#app = :app_val",
                "expression_attr_values": {":app_val": "actions"},
                "expression_attr_names": {"#app": "app"},
                "limit": 200,
            },
            headers=correlation_headers(),
        )

    if response.status_code != 200:
        logger.error("clio scan action logs returned %s: %s", response.status_code, response.text[:300])
        raise UpstreamError(f"clio scan action logs returned {response.status_code}")

    items = response.json().get("items", [])
    items.sort(key=lambda item: item.get("created_at", ""), reverse=True)
    return items
