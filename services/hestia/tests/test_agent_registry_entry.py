import json
from datetime import datetime, timezone

from pydantic import ValidationError

from sophia_models import AgentRegistryEntry


def test_agent_registry_entry_fields_are_snake_case():
    assert set(AgentRegistryEntry.model_fields) == {
        "id",
        "name",
        "role",
        "reports_to",
        "created_at",
        "updated_at",
        "objectives",
        "agent_id",
        "responsibilities",
        "parent_id",
        "profile_enabled",
        "lessons_enabled",
    }
    assert all(
        name == name.lower() and "-" not in name
        for name in AgentRegistryEntry.model_fields
    )


def test_agent_registry_entry_timestamps_are_datetime():
    assert AgentRegistryEntry.model_fields["created_at"].annotation is datetime
    assert AgentRegistryEntry.model_fields["updated_at"].annotation is datetime


def test_agent_registry_entry_instantiates_and_serializes_to_json():
    created = datetime(2026, 1, 1, tzinfo=timezone.utc)
    updated = datetime(2026, 1, 2, tzinfo=timezone.utc)
    entry = AgentRegistryEntry(
        id="sophia",
        name="Ask Sophia",
        role="Knowledge Assistant",
        reports_to="oracle",
        created_at=created,
        updated_at=updated,
    )

    payload = entry.model_dump()
    assert payload == {
        "id": "sophia",
        "name": "Ask Sophia",
        "role": "Knowledge Assistant",
        "reports_to": "oracle",
        "created_at": created,
        "updated_at": updated,
        "objectives": [],
        "agent_id": None,
        "responsibilities": [],
        "parent_id": None,
        "profile_enabled": [],
        "lessons_enabled": True,
    }
    encoded = entry.model_dump_json()
    assert json.loads(encoded) == {
        "id": "sophia",
        "name": "Ask Sophia",
        "role": "Knowledge Assistant",
        "reports_to": "oracle",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-02T00:00:00Z",
        "objectives": [],
        "agent_id": None,
        "responsibilities": [],
        "parent_id": None,
        "profile_enabled": [],
        "lessons_enabled": True,
    }
    assert AgentRegistryEntry.model_validate_json(encoded) == entry


def test_agent_registry_entry_allows_missing_reports_to_and_requires_timestamps():
    created = datetime.now(timezone.utc)
    entry = AgentRegistryEntry(
        id="oracle",
        name="Oracle",
        role="Decision-maker",
        created_at=created,
        updated_at=created,
    )
    assert entry.reports_to is None

    try:
        AgentRegistryEntry(id="x", name="X", role="Role")
    except ValidationError:
        pass
    else:
        raise AssertionError("missing timestamps should fail validation")
