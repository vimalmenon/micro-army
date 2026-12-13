"""Linear client — read the COM backlog for the AI Product Owner."""

import logging

import httpx

from athena_client import UpstreamError
from config import settings

logger = logging.getLogger(__name__)

BACKLOG_QUERY = """
query {
  issues(filter: { team: { key: { eq: "COM" } } }, first: 250) {
    nodes {
      identifier
      title
      description
      createdAt
      startedAt
      completedAt
      state { name }
      priority
      assignee { name }
      parent { identifier }
      url
      labels { nodes { name } }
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

    headers = {
        "Authorization": settings.linear_api_key,
        "Content-Type": "application/json",
    }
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
            "description": n.get("description"),
            "created_at": n.get("createdAt"),
            "started_at": n.get("startedAt"),
            "completed_at": n.get("completedAt"),
            "state": (n.get("state") or {}).get("name"),
            "priority": n.get("priority"),
            "assignee": (
                (n.get("assignee") or {}).get("name") if n.get("assignee") else None
            ),
            "parent": (
                (n.get("parent") or {}).get("identifier") if n.get("parent") else None
            ),
            "url": n.get("url"),
            "labels": [l.get("name") for l in (n.get("labels") or {}).get("nodes", [])],
        }
        for n in nodes
    ]


async def create_issue(
    title: str,
    description: str = "",
    priority: int | None = None,
    parent_id: str | None = None,
) -> dict:
    """Create a Linear issue in the COM team. Returns {identifier, url}."""
    if not settings.linear_api_key:
        raise UpstreamError("LINEAR_API_KEY not set")

    headers = {
        "Authorization": settings.linear_api_key,
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=15.0) as client:
        team_resp = await client.post(
            "https://api.linear.app/graphql",
            json={
                "query": '{ teams(filter: { key: { eq: "COM" } }) { nodes { id } } }'
            },
            headers=headers,
        )
        if team_resp.status_code != 200:
            raise UpstreamError(f"linear returned {team_resp.status_code}")
        teams = ((team_resp.json().get("data") or {}).get("teams") or {}).get(
            "nodes"
        ) or []
        if not teams:
            raise UpstreamError("COM team not found in Linear")
        team_id = teams[0]["id"]

        variables: dict = {
            "i": {"teamId": team_id, "title": title, "description": description}
        }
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


async def update_state(identifier: str, state_name: str) -> dict:
    """Move a COM issue to the named workflow state (e.g. 'In Progress').

    Returns {identifier, state}. Raises UpstreamError if the state is missing.
    """
    if not settings.linear_api_key:
        raise UpstreamError("LINEAR_API_KEY not set")

    headers = {
        "Authorization": settings.linear_api_key,
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=15.0) as client:
        states_resp = await client.post(
            "https://api.linear.app/graphql",
            json={
                "query": '{ workflowStates(filter: { team: { key: { eq: "COM" } } }) '
                "{ nodes { id name } } }"
            },
            headers=headers,
        )
        if states_resp.status_code != 200:
            raise UpstreamError(f"linear returned {states_resp.status_code}")
        nodes = (
            (states_resp.json().get("data") or {}).get("workflowStates") or {}
        ).get("nodes") or []
        state_id = next((n["id"] for n in nodes if n.get("name") == state_name), None)
        if not state_id:
            raise UpstreamError(f"state '{state_name}' not found")

        mutation = (
            "mutation($id: String!, $input: IssueUpdateInput!) { issueUpdate(id: $id, input: $input) "
            "{ success issue { identifier state { name } } } }"
        )
        resp = await client.post(
            "https://api.linear.app/graphql",
            json={
                "query": mutation,
                "variables": {"id": identifier, "input": {"stateId": state_id}},
            },
            headers=headers,
        )

    if resp.status_code != 200:
        raise UpstreamError(f"linear returned {resp.status_code}")
    data = resp.json()
    if data.get("errors"):
        raise UpstreamError("linear graphql returned errors")

    node = (data.get("data") or {}).get("issueUpdate", {}).get("issue", {})
    return {
        "identifier": node.get("identifier"),
        "state": (node.get("state") or {}).get("name"),
    }


async def delete_issue(identifier: str) -> dict:
    """Hard-delete a COM issue from Linear."""
    if not settings.linear_api_key:
        raise UpstreamError("LINEAR_API_KEY not set")

    headers = {
        "Authorization": settings.linear_api_key,
        "Content-Type": "application/json",
    }
    mutation = "mutation($id: String!) { issueDelete(id: $id) { success } }"
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.linear.app/graphql",
            json={"query": mutation, "variables": {"id": identifier}},
            headers=headers,
        )

    if resp.status_code != 200:
        raise UpstreamError(f"linear returned {resp.status_code}")
    data = resp.json()
    if data.get("errors"):
        raise UpstreamError("linear graphql returned errors")

    node = (data.get("data") or {}).get("issueDelete", {})
    return {"identifier": identifier, "deleted": bool(node.get("success"))}


async def get_issue(identifier: str) -> dict:
    """Fetch a single COM issue (title + description + state)."""
    if not settings.linear_api_key:
        raise UpstreamError("LINEAR_API_KEY not set")

    headers = {
        "Authorization": settings.linear_api_key,
        "Content-Type": "application/json",
    }
    query = (
        "query($id: String!) { issue(id: $id) "
        "{ identifier title description createdAt state { name } assignee { id name } } }"
    )
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.linear.app/graphql",
            json={"query": query, "variables": {"id": identifier}},
            headers=headers,
        )

    if resp.status_code != 200:
        raise UpstreamError(f"linear returned {resp.status_code}")
    data = resp.json()
    if data.get("errors"):
        raise UpstreamError("linear graphql returned errors")

    node = (data.get("data") or {}).get("issue")
    if not node:
        raise UpstreamError(f"issue {identifier} not found")
    return {
        "identifier": node.get("identifier"),
        "title": node.get("title"),
        "description": node.get("description"),
        "created_at": node.get("createdAt"),
        "state": (node.get("state") or {}).get("name"),
        "assignee_id": (
            (node.get("assignee") or {}).get("id") if node.get("assignee") else None
        ),
        "assignee": (
            (node.get("assignee") or {}).get("name") if node.get("assignee") else None
        ),
    }


async def update_issue(
    identifier: str, title: str | None = None, description: str | None = None
) -> dict:
    """Update a COM issue's title and/or description."""
    if not settings.linear_api_key:
        raise UpstreamError("LINEAR_API_KEY not set")

    input_fields: dict = {}
    if title is not None:
        input_fields["title"] = title
    if description is not None:
        input_fields["description"] = description
    if not input_fields:
        return {"identifier": identifier}

    headers = {
        "Authorization": settings.linear_api_key,
        "Content-Type": "application/json",
    }
    mutation = (
        "mutation($id: String!, $input: IssueUpdateInput!) { issueUpdate(id: $id, input: $input) "
        "{ success issue { identifier title } } }"
    )
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.linear.app/graphql",
            json={
                "query": mutation,
                "variables": {"id": identifier, "input": input_fields},
            },
            headers=headers,
        )

    if resp.status_code != 200:
        raise UpstreamError(f"linear returned {resp.status_code}")
    data = resp.json()
    if data.get("errors"):
        raise UpstreamError("linear graphql returned errors")

    node = (data.get("data") or {}).get("issueUpdate", {}).get("issue", {})
    return {"identifier": node.get("identifier"), "title": node.get("title")}


async def update_priority(identifier: str, priority: int) -> dict:
    """Set a COM issue's priority (0=None, 1=Urgent, 2=High, 3=Medium, 4=Low)."""
    if not settings.linear_api_key:
        raise UpstreamError("LINEAR_API_KEY not set")

    headers = {
        "Authorization": settings.linear_api_key,
        "Content-Type": "application/json",
    }
    mutation = (
        "mutation($id: String!, $input: IssueUpdateInput!) { issueUpdate(id: $id, input: $input) "
        "{ success issue { identifier priority } } }"
    )
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.linear.app/graphql",
            json={
                "query": mutation,
                "variables": {"id": identifier, "input": {"priority": priority}},
            },
            headers=headers,
        )

    if resp.status_code != 200:
        raise UpstreamError(f"linear returned {resp.status_code}")
    data = resp.json()
    if data.get("errors"):
        raise UpstreamError("linear graphql returned errors")

    node = (data.get("data") or {}).get("issueUpdate", {}).get("issue", {})
    return {"identifier": node.get("identifier"), "priority": node.get("priority")}


async def find_user_by_email(email: str) -> dict:
    """Find a Linear user by email address. Returns {} when no match."""
    if not settings.linear_api_key:
        raise UpstreamError("LINEAR_API_KEY not set")

    headers = {
        "Authorization": settings.linear_api_key,
        "Content-Type": "application/json",
    }
    query = "{ users { nodes { id name email } } }"
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.linear.app/graphql",
            json={"query": query},
            headers=headers,
        )

    if resp.status_code != 200:
        raise UpstreamError(f"linear returned {resp.status_code}")
    data = resp.json()
    if data.get("errors"):
        raise UpstreamError("linear graphql returned errors")

    nodes = ((data.get("data") or {}).get("users") or {}).get("nodes") or []
    user = next(
        (node for node in nodes if (node.get("email") or "").lower() == email.lower()),
        None,
    )
    return (
        {"id": user.get("id"), "name": user.get("name"), "email": user.get("email")}
        if user
        else {}
    )


async def update_assignee(identifier: str, user_id: str) -> dict:
    """Assign a COM issue to a Linear user."""
    if not settings.linear_api_key:
        raise UpstreamError("LINEAR_API_KEY not set")

    headers = {
        "Authorization": settings.linear_api_key,
        "Content-Type": "application/json",
    }
    mutation = (
        "mutation($id: String!, $input: IssueUpdateInput!) { issueUpdate(id: $id, input: $input) "
        "{ success issue { identifier assignee { id name } } } }"
    )
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.linear.app/graphql",
            json={
                "query": mutation,
                "variables": {"id": identifier, "input": {"assigneeId": user_id}},
            },
            headers=headers,
        )

    if resp.status_code != 200:
        raise UpstreamError(f"linear returned {resp.status_code}")
    data = resp.json()
    if data.get("errors"):
        raise UpstreamError("linear graphql returned errors")

    node = (data.get("data") or {}).get("issueUpdate", {}).get("issue", {})
    return {
        "identifier": node.get("identifier"),
        "assignee": (node.get("assignee") or {}).get("name"),
    }
