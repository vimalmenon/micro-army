"""Tests for COM-10541: backend story creation defaults to the active scope profile."""

import asyncio
import logging
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import grooming
import po
import pytest
import retro
import scope_profiles
from athena_client import UpstreamError


def _active(value=None, error=None):
    return patch.object(
        scope_profiles,
        "get_active_profile",
        AsyncMock(return_value=value, side_effect=error),
    )


def _po_create_mocks():
    return (
        patch(
            "po.review_and_refine_story",
            new=AsyncMock(return_value={"description": "d"}),
        ),
        patch(
            "po.create_issue",
            new=AsyncMock(return_value={"identifier": "COM-1", "url": "u"}),
        ),
        patch("po.classify_story_on_create", new=AsyncMock()),
        patch("po._audit", new=AsyncMock()),
    )


@pytest.mark.parametrize(
    ("active", "expected"),
    [
        ("completeautomate", "completeautomate"),
        ("vimalmenon", "vimalmenon"),
        ("admin", "admin"),
        (" default ", "admin"),
        ("mobile", "admin"),
        (None, "admin"),
    ],
)
def test_get_active_story_profile_validates_and_falls_back(active, expected, caplog):
    with _active(value=active):
        assert asyncio.run(scope_profiles.get_active_story_profile()) == expected
    if active in (" default ", "mobile", None):
        assert "falling back to admin" in caplog.text


def test_get_active_story_profile_logs_store_failure(caplog):
    with _active(error=UpstreamError("profiles offline")):
        with caplog.at_level(logging.WARNING, logger="scope_profiles"):
            assert asyncio.run(scope_profiles.get_active_story_profile()) == "admin"
    assert "active scope profile lookup failed" in caplog.text
    assert "falling back to admin" in caplog.text
    assert "profiles offline" in caplog.text


def test_create_story_defaults_to_quota_profile():
    review, create, classify, audit = _po_create_mocks()
    with (
        patch(
            "po.get_allocations",
            new=AsyncMock(
                return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
            ),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=[])),
        review as refine,
        create as make,
        classify,
        audit,
    ):
        result = asyncio.run(po.create_story("Story", "desc", 2))

    assert make.await_args.args[4] == ["profile:completeautomate"]
    assert refine.await_args.args[0]["labels"] == ["profile:completeautomate"]
    assert result["profile_choice"]["source"] == "quota_deficit"


def test_create_story_quota_profile_is_independent_of_active_store():
    review, create, classify, audit = _po_create_mocks()
    with (
        patch(
            "po.get_allocations",
            new=AsyncMock(
                return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
            ),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=[])),
        _active(error=UpstreamError("profiles offline")),
        review,
        create as make,
        classify,
        audit,
    ):
        asyncio.run(po.create_story("Story", "desc", 2))

    assert make.await_args.args[4] == ["profile:completeautomate"]


def test_create_story_explicit_profile_wins_without_store_read():
    review, create, classify, audit = _po_create_mocks()
    with (
        _active(value="completeautomate") as active,
        review,
        create as make,
        classify,
        audit,
    ):
        asyncio.run(po.create_story("Story", "desc", 2, profile="vimalmenon"))

    assert make.await_args.args[4] == ["profile:vimalmenon"]
    active.assert_not_awaited()


def _input_mocks():
    return (
        patch(
            "po._generate_text_with_lessons",
            new=AsyncMock(
                return_value='{"title":"Dark mode","description":"Add","priority":2}'
            ),
        ),
        patch("po._load_story_template", new=AsyncMock(return_value=None)),
        patch("po._story_template_text", new=AsyncMock(return_value="")),
        patch("po._record_story_template_use", new=AsyncMock(return_value={})),
        patch(
            "po.create_issue",
            new=AsyncMock(return_value={"identifier": "COM-2", "url": "u"}),
        ),
        patch("po.classify_story_on_create", new=AsyncMock()),
    )


def test_create_story_from_input_defaults_to_quota_profile():
    generate, load, text, record, create, classify = _input_mocks()
    with (
        patch(
            "po.get_allocations",
            new=AsyncMock(
                return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
            ),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=[])),
        patch.object(
            po.scope_profiles,
            "get_profile_focus",
            new=AsyncMock(return_value={"profile": "completeautomate", "focus": ""}),
        ),
        generate,
        load,
        text,
        record,
        create as make,
        classify,
    ):
        result = asyncio.run(po.create_story_from_input("add dark mode"))

    assert result["identifier"] == "COM-2"
    assert make.await_args.kwargs["labels"] == ["profile:completeautomate"]
    assert result["profile_choice"]["source"] == "quota_deficit"


def test_create_story_from_input_quota_profile_is_independent_of_active_store():
    generate, load, text, record, create, classify = _input_mocks()
    with (
        patch(
            "po.get_allocations",
            new=AsyncMock(
                return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
            ),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=[])),
        patch.object(
            po.scope_profiles,
            "get_profile_focus",
            new=AsyncMock(return_value={"profile": "completeautomate", "focus": ""}),
        ),
        _active(error=UpstreamError("profiles offline")),
        generate,
        load,
        text,
        record,
        create as make,
        classify,
    ):
        asyncio.run(po.create_story_from_input("add dark mode"))

    assert make.await_args.kwargs["labels"] == ["profile:completeautomate"]


def test_create_story_from_input_explicit_profile_wins():
    generate, load, text, record, create, classify = _input_mocks()
    with (
        _active(value="completeautomate") as active,
        generate,
        load,
        text,
        record,
        create as make,
        classify,
    ):
        asyncio.run(po.create_story_from_input("add dark mode", profile="vimalmenon"))

    assert make.await_args.kwargs["labels"] == ["profile:vimalmenon"]
    active.assert_not_awaited()


@pytest.mark.parametrize("decision", ["approved", "denied", "postponed"])
def test_decide_uses_quota_profile_for_approved_story(decision, caplog):
    create = AsyncMock(return_value={"identifier": "COM-3"})
    with (
        patch(
            "po.get_allocations",
            new=AsyncMock(
                return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
            ),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=[])),
        patch("po.create_issue", new=create),
        patch("po.record_decision", new=AsyncMock()),
    ):
        asyncio.run(po.decide("Title", "desc", 2, decision))

    if decision == "approved":
        assert create.await_args.kwargs["labels"] == ["profile:completeautomate"]
    else:
        create.assert_not_awaited()


def test_decide_explicit_profile_wins_and_quota_default(caplog):
    create = AsyncMock(return_value={"identifier": "COM-4"})
    with (
        patch(
            "po.get_allocations",
            new=AsyncMock(
                return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
            ),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=[])),
        patch("po.create_issue", new=create),
        patch("po.record_decision", new=AsyncMock()),
    ):
        asyncio.run(po.decide("Title", "desc", 2, "approved", profile="vimalmenon"))
    assert create.await_args.kwargs["labels"] == ["profile:vimalmenon"]

    create.reset_mock()
    with (
        patch(
            "po.get_allocations",
            new=AsyncMock(
                return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
            ),
        ),
        patch("po.get_backlog", new=AsyncMock(return_value=[])),
        patch("po.create_issue", new=create),
        patch("po.record_decision", new=AsyncMock()),
    ):
        asyncio.run(po.decide("Title", "desc", 2, "approved"))
    assert create.await_args.kwargs["labels"] == ["profile:completeautomate"]


def _split_mocks():
    return (
        patch(
            "grooming.create_issue",
            new=AsyncMock(return_value={"identifier": "P-1"}),
        ),
        patch("grooming.update_state", new=AsyncMock()),
        patch("grooming.get_analysis", new=AsyncMock(return_value={})),
        patch(
            "grooming.analyze_story",
            new=AsyncMock(return_value={"code_inspected": True}),
        ),
    )


def _parent(labels=None):
    parent = {
        "identifier": "P",
        "state": "Grooming",
        "title": "Parent",
        "priority": 2,
    }
    if labels is not None:
        parent["labels"] = labels
    return parent


def test_grooming_split_child_defaults_to_quota_profile():
    create, update, get_analysis, analyze = _split_mocks()
    with (
        patch(
            "grooming.get_allocations",
            new=AsyncMock(
                return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
            ),
        ),
        patch("grooming.get_backlog", new=AsyncMock(return_value=[])),
        create as make,
        update,
        get_analysis,
        analyze,
    ):
        result = asyncio.run(
            grooming.split_story(
                _parent(),
                [
                    {
                        "title": "Small",
                        "description": "",
                        "effort": "S",
                        "affected_files": ["f"],
                    }
                ],
            )
        )

    assert result["created"] == ["P-1"]
    assert make.await_args.args[4] == ["profile:completeautomate"]


def test_grooming_split_quota_profile_is_independent_of_active_store(caplog):
    create, update, get_analysis, analyze = _split_mocks()
    with (
        patch(
            "grooming.get_allocations",
            new=AsyncMock(
                return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
            ),
        ),
        patch("grooming.get_backlog", new=AsyncMock(return_value=[])),
        _active(error=UpstreamError("profiles offline")),
        create as make,
        update,
        get_analysis,
        analyze,
    ):
        asyncio.run(
            grooming.split_story(
                _parent(),
                [
                    {
                        "title": "Small",
                        "description": "",
                        "effort": "S",
                        "affected_files": ["f"],
                    }
                ],
            )
        )

    assert make.await_args.args[4] == ["profile:completeautomate"]


@pytest.mark.parametrize(
    ("labels", "expected"),
    [
        (["profile:vimalmenon"], ["profile:vimalmenon"]),
        (["profile:vimalmenon", "profile:admin"], ["profile:vimalmenon"]),
    ],
)
def test_grooming_split_parent_profile_wins_and_is_single(labels, expected):
    create, update, get_analysis, analyze = _split_mocks()
    with (
        _active(value="completeautomate") as active,
        create as make,
        update,
        get_analysis,
        analyze,
    ):
        asyncio.run(
            grooming.split_story(
                _parent(labels),
                [
                    {
                        "title": "Small",
                        "description": "",
                        "effort": "S",
                        "affected_files": ["f"],
                    }
                ],
            )
        )

    assert make.await_args.args[4] == expected
    active.assert_not_awaited()


def _retro_client():
    client = AsyncMock()
    client.get_backlog = AsyncMock(return_value=[])
    client.create_issue = AsyncMock(return_value={"identifier": "COM-10"})
    client.add_label = AsyncMock(return_value={"identifier": "COM-10"})
    client.add_comment = AsyncMock(return_value={"id": "c"})
    client.update_state = AsyncMock(return_value={"identifier": "COM-10"})
    return client


def test_retro_story_defaults_to_active_profile():
    client = _retro_client()
    with (
        _active(value="completeautomate") as active,
        patch.object(retro, "mnemosyne_client", client),
    ):
        asyncio.run(retro.publish_daily_retro(date(2026, 12, 22), "desc"))

    assert client.create_issue.await_args.kwargs["labels"] == [
        "profile:completeautomate"
    ]
    active.assert_awaited_once()


def test_retro_story_store_failure_falls_back_to_admin(caplog):
    client = _retro_client()
    with (
        _active(error=UpstreamError("profiles offline")),
        patch.object(retro, "mnemosyne_client", client),
        caplog.at_level(logging.WARNING, logger="scope_profiles"),
    ):
        asyncio.run(retro.publish_daily_retro(date(2026, 12, 22), "desc"))

    assert client.create_issue.await_args.kwargs["labels"] == ["profile:admin"]
    assert "falling back to admin" in caplog.text


def test_retro_story_explicit_profile_wins():
    client = _retro_client()
    with (
        _active(value="completeautomate") as active,
        patch.object(retro, "mnemosyne_client", client),
    ):
        asyncio.run(
            retro.publish_daily_retro(date(2026, 12, 22), "desc", profile="vimalmenon")
        )

    assert client.create_issue.await_args.kwargs["labels"] == ["profile:vimalmenon"]
    active.assert_not_awaited()


def _split_apply(client, admin_headers, labels):
    parent = {
        "identifier": "COM-500",
        "title": "Parent",
        "state": "Grooming",
        "priority": 2,
        "labels": labels,
    }
    create = AsyncMock(return_value={"identifier": "COM-501"})
    with patch.multiple(
        "src.main",
        get_backlog=AsyncMock(return_value=[parent]),
        get_allocations=AsyncMock(
            return_value={"admin": 20, "vimalmenon": 30, "completeautomate": 50}
        ),
        create_issue=create,
        update_state=AsyncMock(),
        delete_issue=AsyncMock(),
    ):
        response = client.post(
            "/api/v1/po/grooming/split/apply",
            headers=admin_headers,
            json={"parent_identifier": "COM-500", "items": [{"title": "Child"}]},
        )
    return response, create


def test_split_apply_defaults_to_quota_profile(client, admin_headers):
    response, create = _split_apply(client, admin_headers, [])
    assert response.status_code == 200
    assert create.await_args.args[4] == ["profile:completeautomate"]


def test_split_apply_quota_profile_is_independent_of_active_store(
    client, admin_headers, caplog
):
    with _active(error=UpstreamError("profiles offline")):
        response, create = _split_apply(client, admin_headers, ["feature:ui"])
    assert response.status_code == 200
    assert create.await_args.args[4] == ["profile:completeautomate"]


def test_split_apply_parent_profile_wins(client, admin_headers):
    with _active(value="completeautomate") as active:
        response, create = _split_apply(
            client,
            admin_headers,
            ["profile:vimalmenon", "profile:admin"],
        )
    assert response.status_code == 200
    assert create.await_args.args[4] == ["profile:vimalmenon"]
    active.assert_not_awaited()


def test_create_story_route_omitted_profile_forwards_none(client):
    with patch(
        "sophia_routes.create_story",
        new=AsyncMock(return_value={"identifier": "COM-20", "url": None}),
    ) as create:
        response = client.post("/po/create-story", json={"title": "New"})
    assert response.status_code == 200
    assert create.await_args.args[6] is None
    assert create.await_args.args[7] is None


def test_create_from_input_route_omitted_profile_forwards_none(client):
    with patch(
        "sophia_routes.create_story_from_input",
        new=AsyncMock(
            return_value={
                "identifier": "COM-21",
                "url": None,
                "title": "New",
                "description": "",
                "priority": 3,
            }
        ),
    ) as create:
        response = client.post("/po/create-from-input", json={"input": "New"})
    assert response.status_code == 200
    create.assert_awaited_once_with("New", None, None)


def test_create_from_input_route_rejects_unknown_profile(client):
    with patch("sophia_routes.create_story_from_input", new=AsyncMock()) as create:
        response = client.post(
            "/po/create-from-input", json={"input": "New", "profile": "mobile"}
        )
    assert response.status_code == 422
    create.assert_not_awaited()
