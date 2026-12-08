"""Linear client — read the COM backlog for the AI Product Owner."""

import logging

import httpx

from athena_client import UpstreamError
from config import settings

logger = logging.getLogger(__name__)

BACKLOG_QUERY = """
query {
  issues(filter: { team: { key: { eq: "COM" } } }, first: 100) {
    nodes {
      identifier
      title
      state { name }
      priority
      parent { identifier }
      url
    }
  }
}
"""


async def get_backlog() -> list[dict]:
    """Fetch the COM backlog (stories + epics) from Linear.

    Returns a list of dicts with keys identifier/title/state/priority/parent/url.
    Returns [] when LINEAR_API_KEY is unset (fail-soft so the service still boots).
    """
    if not settings.linear_api_key:
        logger.warning("LINEAR_API_KEY not set; returning empty backlog")
        return []

    headers = {"Authorization": settings.linear_api_key, "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.linear.app/graphql",
            json={"query": BACKLOG_QUERY},
            headers=headers,
        )

    if resp.status_code != 200:
        logger.error("linear returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"linear returned {resp.status_code}")

    data = resp.json()
    if data.get("errors"):
        logger.error("linear graphql errors: %s", data["errors"])
        raise UpstreamError("linear graphql returned errors")

    nodes = (data.get("data") or {}).get("issues", {}).get("nodes", [])
    return [
        {
            "identifier": n.get("identifier"),
            "title": n.get("title"),
            "state": (n.get("state") or {}).get("name"),
            "priority": n.get("priority"),
            "parent": (n.get("parent") or {}).get("identifier") if n.get("parent") else None,
            "url": n.get("url"),
        }
        for n in nodes
    ]
