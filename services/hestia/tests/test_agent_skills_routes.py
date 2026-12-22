"""Route tests for agent skills, kill switch and effective prompt snapshots."""

from copy import deepcopy
from unittest.mock import AsyncMock, patch

import agent_skills as skills


SKILL = {
    "id": "skill-1",
    "agent_id": "po",
    "name": "Write clearly",
    "content": "Use short sentences.",
    "description": "",
    "version": 1,
    "status": "active",
    "retired_at": None,
    "scope": "role",
    "scope_id": "po",
    "profile_id": "",
    "digest": skills.skill_digest(
        {"name": "Write clearly", "version": 1, "content": "Use short sentences."}
    ),
    "digest_run_id": "",
    "created_at": "2026-01-01T00:00:00+00:00",
    "updated_at": "2026-01-01T00:00:00+00:00",
    "created_by": "po",
    "updated_by": "po",
    "history": [],
}
RESOLVED = {
    "agent_id": "po",
    "profile_id": "vimalmenon",
    "precedence": list(skills.SCOPE_PRECEDENCE),
    "groups": [],
    "skills": [SKILL],
    "items": [SKILL],
    "disabled": False,
    "disabled_by": None,
    "digest_run_id": "run-1",
    "prompt_block": skills.format_skills_block([SKILL]),
    "caps": {},
}
KILL_SWITCH = {
    "global": False,
    "roles": ["po"],
    "profiles": [],
    "profile_roles": [],
    "scopes": {},
    "reason": "maintenance",
    "disabled": True,
    "updated_at": "2026-01-01T00:00:00+00:00",
}
SNAPSHOT = {
    "id": "snap-1",
    "agent_id": "po",
    "profile_id": "vimalmenon",
    "digest_run_id": "run-1",
    "recorded_at": "2026-01-01T00:00:00+00:00",
    "effective_prompt": "system\n\n" + RESOLVED["prompt_block"],
    "prompt_sha256": "abc",
    "skills": [SKILL],
    "skill_ids": ["skill-1"],
    "skill_digests": [SKILL["digest"]],
    "skills_digest": "def",
    "metadata": {},
}


def test_list_add_and_retire_skills(client, admin_headers):
    with patch("src.main.list_agent_skills", AsyncMock(return_value=[SKILL])) as fetch:
        response = client.get("/api/v1/agent-skills/po", headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == {"agent_id": "po", "items": [SKILL]}
    fetch.assert_awaited_once()

    body = {"name": "Write clearly", "content": "Use short sentences."}
    with patch("src.main.add_agent_skill", AsyncMock(return_value=SKILL)) as add:
        response = client.post(
            "/api/v1/agent-skills/po", headers=admin_headers, json=body
        )
    assert response.status_code == 200
    assert response.json() == SKILL
    add.assert_awaited_once()

    with patch("src.main.retire_agent_skill", AsyncMock(return_value=SKILL)) as retire:
        response = client.post(
            "/api/v1/agent-skills/po/skill-1/retire", headers=admin_headers
        )
    assert response.status_code == 200
    retire.assert_awaited_once()


def test_resolve_and_snapshot_routes(client, admin_headers):
    with patch(
        "src.main.resolve_agent_skills", AsyncMock(return_value=RESOLVED)
    ) as resolve:
        response = client.get(
            "/api/v1/agent-skills/po/resolved",
            headers=admin_headers,
            params={"profile_id": "vimalmenon", "digest_run_id": "run-1"},
        )
    assert response.status_code == 200
    assert response.json()["skills"][0]["name"] == "Write clearly"
    resolve.assert_awaited_once_with(
        "po", profile_id="vimalmenon", digest_run_id="run-1"
    )

    with patch(
        "src.main.list_effective_prompt_snapshots",
        AsyncMock(return_value=[SNAPSHOT]),
    ) as fetch:
        response = client.get(
            "/api/v1/effective-prompt-snapshots",
            headers=admin_headers,
            params={"agent_id": "po", "digest_run_id": "run-1"},
        )
    assert response.status_code == 200
    assert response.json()["items"][0]["id"] == "snap-1"
    fetch.assert_awaited_once()


def test_kill_switch_routes(client, admin_headers):
    with patch("src.main.get_skill_kill_switch", AsyncMock(return_value=KILL_SWITCH)):
        response = client.get("/api/v1/agent-skills/kill-switch", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["roles"] == ["po"]
    assert response.json()["disabled"] is True

    with patch(
        "src.main.set_skill_kill_switch", AsyncMock(return_value=KILL_SWITCH)
    ) as setter:
        response = client.post(
            "/api/v1/agent-skills/kill-switch",
            headers=admin_headers,
            json={
                "scope": "role",
                "scope_id": "po",
                "disabled": True,
                "reason": "maintenance",
            },
        )
    assert response.status_code == 200
    setter.assert_awaited_once()
