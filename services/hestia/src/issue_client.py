"""Issue backend selector."""

from config import settings


def _selected():
    if settings.issue_store == "mnemosyne":
        import mnemosyne_client

        return mnemosyne_client

    import linear_client

    return linear_client


async def get_backlog(*, compact: bool = False) -> list[dict]:
    if settings.issue_store == "mnemosyne" and compact:
        return await _selected().get_backlog(compact=True)
    return await _selected().get_backlog()


async def list_issues(*, limit: int | None = None) -> list[dict]:
    """List issues from the selected backend (optional client-side limit)."""
    issues = await _selected().get_backlog()
    if limit is not None:
        return issues[:limit]
    return issues


async def create_issue(
    title: str,
    description: str = "",
    priority: int | None = None,
    parent_id: str | None = None,
    labels: list[str] | None = None,
) -> dict:
    return await _selected().create_issue(title, description, priority, parent_id, labels)


async def update_state(identifier: str, state_name: str) -> dict:
    return await _selected().update_state(identifier, state_name)


async def record_qa_review(
    identifier: str,
    verdict: str,
    findings: str = "",
    evidence: list[str] | str | None = None,
    reviewer: str = "quality-analyst",
    *,
    submission_token: str | None = None,
) -> dict:
    if settings.issue_store == "mnemosyne":
        return await _selected().record_qa_review(
            identifier,
            verdict,
            findings,
            evidence,
            reviewer,
            submission_token=submission_token,
        )
    return await _selected().record_qa_review(
        identifier, verdict, findings, evidence, reviewer
    )


async def add_comment(identifier: str, body: str) -> dict:
    return await _selected().add_comment(identifier, body)


async def add_label(identifier: str, label: str) -> dict:
    """Add a label through the selected issue backend."""
    return await _selected().add_label(identifier, label)


async def delete_issue(identifier: str) -> dict:
    return await _selected().delete_issue(identifier)


async def get_issue(identifier: str) -> dict:
    return await _selected().get_issue(identifier)


async def update_issue(
    identifier: str,
    title: str | None = None,
    description: str | None = None,
    *,
    parent_id: str | None = None,
) -> dict:
    if parent_id is not None:
        if settings.issue_store != "mnemosyne":
            raise ValueError("parent updates require the Mnemosyne issue backend")
        return await _selected().update_issue(
            identifier, title, description, parent_id=parent_id
        )
    return await _selected().update_issue(identifier, title, description)


async def update_priority(identifier: str, priority: int) -> dict:
    return await _selected().update_priority(identifier, priority)


async def find_user_by_email(email: str) -> dict:
    return await _selected().find_user_by_email(email)


async def update_assignee(identifier: str, user_id: str) -> dict:
    return await _selected().update_assignee(identifier, user_id)
