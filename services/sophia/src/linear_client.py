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


async def create_issue(
    title: str, description: str = "", priority: int | None = None, parent_id: str | None = None
) -> dict:
    """Create a Linear issue in the COM team. Returns {identifier, url}."""
    if not settings.linear_api_key:
        raise UpstreamError("LINEAR_API_KEY not set")

    headers = {"Authorization": settings.linear_api_key, "Content-Type": "application/json"}

    async with httpx.AsyncClient(timeout=15.0) as client:
        team_resp = await client.post(
            "https://api.linear.app/graphql",
            json={"query": '{ teams(filter: { key: { eq: "COM" } }) { nodes { id } } }'},
            headers=headers,
        )
        if team_resp.status_code != 200:
            raise UpstreamError(f"linear returned {team_resp.status_code}")
        teams = ((team_resp.json().get("data") or {}).get("teams") or {}).get("nodes") or []
        if not teams:
            raise UpstreamError("COM team not found in Linear")
        team_id = teams[0]["id"]

        variables: dict = {"i": {"teamId": team_id, "title": title, "description": description}}
        if priority is not None:
            variables["i"]["priority"] = priority
        if parent_id:
            variables["i"]["parentId"] = parent_id

        mutation = (
            "mutation($i: IssueCreateInput!) { issueCreate(input: $i) "
            "{ success issue { identifier url } } }"
        )
        resp = await client.post(
            "https://api.linear.app/graphql",
            json={"query": mutation, "variables": variables},
            headers=headers,
        )

    if resp.status_code != 200:
        logger.error("linear create returned %s: %s", resp.status_code, resp.text[:300])
        raise UpstreamError(f"linear returned {resp.status_code}")

    data = resp.json()
    if data.get("errors"):
        logger.error("linear create errors: %s", data["errors"])
        raise UpstreamError("linear graphql returned errors")

    node = (data.get("data") or {}).get("issueCreate", {}).get("issue", {})
    return {"identifier": node.get("identifier"), "url": node.get("url")}
