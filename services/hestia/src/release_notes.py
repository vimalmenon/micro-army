"""GitHub release notes aggregation."""

import logging

import httpx
from shared.correlation import correlation_headers

GITHUB_OWNER = "vimalmenon"
GITHUB_REPOS = ["micro-army", "web", "homelab-army"]

logger = logging.getLogger(__name__)


async def get_release_notes(per_repo: int = 30) -> list[dict]:
    """Return recently merged pull requests across the Complete Automate repos."""
    releases: list[dict] = []
    headers = {
        "User-Agent": "complete-automate",
        "Accept": "application/vnd.github+json",
        **correlation_headers(),
    }

    async with httpx.AsyncClient(timeout=10.0) as client:
        for repo in GITHUB_REPOS:
            try:
                response = await client.get(
                    f"https://api.github.com/repos/{GITHUB_OWNER}/{repo}/pulls"
                    f"?state=closed&sort=updated&direction=desc&per_page={per_repo}",
                    headers=headers,
                )
                response.raise_for_status()

                for pull_request in response.json():
                    if pull_request.get("merged_at") is None:
                        continue
                    releases.append(
                        {
                            "repo": repo,
                            "number": pull_request["number"],
                            "title": pull_request["title"],
                            "merged_at": pull_request["merged_at"],
                            "html_url": pull_request["html_url"],
                        }
                    )
            except Exception as exc:  # noqa: BLE001 — release notes must fail soft
                logger.warning("failed to fetch release notes for %s: %s", repo, exc)

    return sorted(releases, key=lambda release: release["merged_at"], reverse=True)
