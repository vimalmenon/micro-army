import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock, patch

import pytest
import scope_profile_schema
import scope_profiles
from scope_profile_schema import (
    DEFAULT_ALLOCATIONS_MAP,
    SCOPE_PROFILE_SCHEMA_VERSION,
    ProfileValidationError,
    default_allocations_map,
    resolve_allocations_map,
    stored_allocation_violations,
    validate_allocations,
    validate_profile_payload,
)


def _store(initial):
    holder = {"item": initial}

    async def _get(app, id_):
        return holder["item"]

    async def _put(app, id_, **fields):
        holder["item"] = {"app": app, "id": id_, **fields}
        return holder["item"]

    return AsyncMock(side_effect=_get), AsyncMock(side_effect=_put)


def _errors(payload, mode="create"):
    with pytest.raises(ProfileValidationError) as exc_info:
        validate_profile_payload(payload, mode=mode)
    return exc_info.value


def test_create_payload_normalizes_and_trims_values():
    result = validate_profile_payload(
        {
            "name": "  work-copy  ",
            "label": "  Work copy  ",
            "scope_text": "  Scope body  ",
            "in_scope": ["  Platform ", "billing"],
            "out_of_scope": ["  Finance  "],
        }
    )

    assert result == {
        "name": "work-copy",
        "label": "Work copy",
        "scope_text": "Scope body",
        "in_scope": ["Platform", "billing"],
        "out_of_scope": ["Finance"],
    }


def test_business_intent_normalizes_and_deduplicates_lists():
    result = validate_profile_payload(
        {
            "name": "work",
            "business_intent": {
                "product": "  Console  ",
                "audience": None,
                "goals": [" Ship faster ", "SHIP FASTER", "Improve quality"],
                "outcomes": [" More releases ", "more releases"],
            },
        }
    )

    assert result["business_intent"] == {
        "what": "Console",
        "audience": "",
        "goals": ["Ship faster", "Improve quality"],
        "metrics": ["More releases"],
    }


def test_business_intent_accepts_canonical_what_and_metrics_payload():
    result = validate_profile_payload(
        {
            "name": "work",
            "business_intent": {
                "what": "  AI automation consultancy marketing site  ",
                "audience": " Prospective clients ",
                "goals": [" Grow leads ", "grow leads", "Improve SEO"],
                "metrics": [" Booked consultations ", "booked consultations"],
            },
        }
    )
    assert result["business_intent"] == {
        "what": "AI automation consultancy marketing site",
        "audience": "Prospective clients",
        "goals": ["Grow leads", "Improve SEO"],
        "metrics": ["Booked consultations"],
    }
    assert set(result["business_intent"]) == {"what", "audience", "goals", "metrics"}


def test_business_intent_empty_object_replaces_but_null_is_omitted():
    assert validate_profile_payload({"business_intent": {}}, mode="update") == {
        "business_intent": {"what": "", "audience": "", "goals": [], "metrics": []},
    }
    assert validate_profile_payload({"name": "work", "business_intent": None}) == {
        "name": "work"
    }


@pytest.mark.parametrize("intent", ["console", []])
def test_business_intent_requires_object(intent):
    error = _errors({"name": "work", "business_intent": intent})

    assert error.errors == [
        {
            "field": "business_intent",
            "code": "invalid_type",
            "message": "business_intent must be an object",
        }
    ]


def test_business_intent_collects_nested_errors():
    error = _errors(
        {
            "business_intent": {
                "extra": True,
                "product": "p" * 501,
                "audience": 3,
                "goals": [" ", 2, "x" * 201] + ["goal"] * 18,
                "outcomes": "result",
            }
        },
        mode="update",
    )

    assert [(item["field"], item["code"]) for item in error.errors] == [
        ("business_intent.extra", "unknown_field"),
        ("business_intent.product", "too_long"),
        ("business_intent.audience", "invalid_type"),
        ("business_intent.goals", "too_many"),
        ("business_intent.goals", "invalid_value"),
        ("business_intent.goals", "invalid_type"),
        ("business_intent.goals", "too_long"),
        ("business_intent.outcomes", "invalid_type"),
    ]


@pytest.mark.parametrize(
    "name,code,message_part",
    [
        (None, "required", "profile name is required"),
        ("   ", "required", "profile name is required"),
        ("Work", "invalid_value", "lowercase"),
        ("work copy", "invalid_value", "lowercase"),
        ("-work", "invalid_value", "lowercase"),
        ("a" * 49, "too_long", "at most 48"),
        ("allocations", "invalid_value", "reserved"),
        (123, "invalid_type", "string"),
    ],
)
def test_name_rules(name, code, message_part):
    error = _errors({"name": name})

    assert error.errors[0]["field"] == "name"
    assert error.errors[0]["code"] == code
    assert message_part in error.errors[0]["message"]


def test_name_accepts_digits_hyphens_and_underscores():
    payload = validate_profile_payload({"name": "2026-q4_plan"})

    assert payload["name"] == "2026-q4_plan"


def test_unknown_field_is_reported_and_known_fields_still_validated():
    error = _errors({"name": "work", "colour": "blue", "label": "x" * 121})

    codes = {(e["field"], e["code"]) for e in error.errors}
    assert ("colour", "unknown_field") in codes
    assert ("label", "too_long") in codes
    assert error.errors[0]["field"] == "colour"


def test_label_rules():
    error = _errors({"name": "work", "label": "line one\nline two"})
    assert error.errors[0]["field"] == "label"
    assert error.errors[0]["code"] == "invalid_value"

    error = _errors({"name": "work", "label": 42})
    assert error.errors[0]["code"] == "invalid_type"


def test_scope_text_rules():
    error = _errors({"name": "work", "scope_text": "   "})
    assert error.errors[0]["field"] == "scope_text"
    assert error.errors[0]["code"] == "invalid_value"

    error = _errors({"name": "work", "scope_text": "x" * 4001})
    assert error.errors[0]["code"] == "too_long"

    error = _errors({"name": "work", "scope_text": ["bad"]})
    assert error.errors[0]["code"] == "invalid_type"


def test_list_rules_collect_item_level_errors():
    error = _errors(
        {
            "name": "work",
            "in_scope": ["a", "A", "", 7, "x" * 201],
        }
    )
    codes = [e["code"] for e in error.errors]
    assert error.errors[0]["field"] == "in_scope"
    assert codes == ["duplicate", "invalid_value", "invalid_type", "too_long"]


def test_list_not_a_list_and_too_many_items():
    error = _errors({"name": "work", "in_scope": "platform"})
    assert error.errors[0]["code"] == "invalid_type"

    error = _errors({"name": "work", "in_scope": [f"item-{i}" for i in range(51)]})
    assert error.errors[0]["code"] == "too_many"


def test_out_of_scope_overlap_is_a_cross_field_error():
    error = _errors(
        {
            "name": "work",
            "in_scope": ["Billing", "platform"],
            "out_of_scope": ["billing", "finance"],
        }
    )

    assert len(error.errors) == 1
    assert error.errors[0]["field"] == "out_of_scope"
    assert error.errors[0]["code"] == "cross_field"
    assert "billing" in error.errors[0]["message"].lower()


def test_multiple_errors_are_returned_together():
    error = _errors({"name": "Bad Name", "label": "x" * 121, "scope_text": "  "})

    assert len(error.errors) == 3
    assert {e["field"] for e in error.errors} == {"name", "label", "scope_text"}
    assert error.field == "name"
    assert "Bad Name" not in str(error)


def test_update_requires_at_least_one_mutable_field():
    error = _errors({"label": None, "scope_text": None}, mode="update")

    assert error.errors[0]["field"] == "payload"
    assert error.errors[0]["code"] == "cross_field"


def test_update_allows_expected_version_only_and_rejects_unknown_fields():
    payload = validate_profile_payload({"expected_version": 3}, mode="update")
    assert payload == {"expected_version": 3}

    error = _errors({"expected_version": -1}, mode="update")
    assert error.errors[0]["field"] == "expected_version"
    assert error.errors[0]["code"] == "invalid_value"

    error = _errors({"name": "work"}, mode="update")
    assert error.errors[0]["field"] == "name"
    assert error.errors[0]["code"] == "unknown_field"


def test_clone_mode_only_allows_name_and_label():
    payload = validate_profile_payload(
        {"name": "clone", "label": "Clone"}, mode="clone"
    )
    assert payload == {"name": "clone", "label": "Clone"}

    error = _errors({"name": "clone", "scope_text": "nope"}, mode="clone")
    assert error.errors[0]["field"] == "scope_text"
    assert error.errors[0]["code"] == "unknown_field"


def test_cross_field_helper_tolerates_non_string_and_non_list_values():
    assert scope_profile_schema.cross_field_list_errors(None, ["x"]) == []
    assert scope_profile_schema.cross_field_list_errors(["x"], "x") == []
    assert scope_profile_schema.cross_field_list_errors(["x"], [1, "x"]) == [
        {
            "field": "out_of_scope",
            "code": "cross_field",
            "message": "out_of_scope entry 'x' also appears in in_scope",
        }
    ]


def test_validate_payload_rejects_unknown_mode_and_non_object_payload():
    with pytest.raises(ValueError, match="unknown validation mode"):
        validate_profile_payload({"name": "work"}, mode="delete")

    with pytest.raises(ProfileValidationError) as exc_info:
        validate_profile_payload(["work"])

    assert exc_info.value.errors[0]["field"] == "payload"
    assert exc_info.value.errors[0]["code"] == "invalid_type"


def test_validation_error_detail_carries_version_and_field_errors():
    error = _errors({"name": "Bad Name"})
    detail = error.to_detail()

    assert detail["schema_version"] == SCOPE_PROFILE_SCHEMA_VERSION == 1
    assert detail["field"] == "name"
    assert detail["errors"][0]["field"] == "name"
    assert detail["message"] == error.errors[0]["message"]


def test_schema_metadata_matches_enforced_limits():
    schema = scope_profile_schema.SCOPE_PROFILE_SCHEMA

    assert schema["version"] == SCOPE_PROFILE_SCHEMA_VERSION
    assert schema["fields"]["name"]["pattern"] == scope_profile_schema.NAME_PATTERN
    assert "allocations" in schema["fields"]["name"]["reserved"]
    assert schema["fields"]["in_scope"]["max_items"] == 50


def test_schema_exposes_allocations_map():
    fields = scope_profile_schema.SCOPE_PROFILE_SCHEMA["fields"]
    allocations_map = fields["allocations_map"]

    assert allocations_map["required"] is False
    assert allocations_map["keys"] == ["admin", "vimalmenon", "completeautomate"]
    assert allocations_map["default"] == {
        "admin": 20,
        "vimalmenon": 30,
        "completeautomate": 50,
    }
    assert "allocations" not in fields


def test_default_allocations_map_returns_independent_copies():
    expected = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
    allocations = default_allocations_map()
    assert allocations == expected

    allocations["admin"] = 99

    assert DEFAULT_ALLOCATIONS_MAP == expected
    assert default_allocations_map() == expected


@pytest.mark.parametrize(
    "item",
    [
        None,
        [],
        {},
        {"profiles": {"admin": {"name": "admin"}}},
        {"name": "admin", "scope_text": "Original scope"},
        {"allocations_map": None},
    ],
)
def test_resolve_allocations_map_defaults_for_legacy_items(item):
    assert resolve_allocations_map(item) == DEFAULT_ALLOCATIONS_MAP


def test_resolve_allocations_map_returns_validated_copy():
    allocations = {"completeautomate": 45, "vimalmenon": 30, "admin": 25}
    resolved = resolve_allocations_map({"allocations_map": allocations})

    assert resolved == allocations
    assert resolved is not allocations


@pytest.mark.parametrize(
    "allocations",
    [
        {},
        {"admin": 20, "vimalmenon": 30, "completeautomate": 49},
        {"admin": 20, "vimalmenon": 30, "completeautomate": 50, "extra": 0},
        {"admin": True, "vimalmenon": 30, "completeautomate": 69},
    ],
)
def test_resolve_allocations_map_rejects_invalid_map(allocations):
    with pytest.raises(ProfileValidationError):
        resolve_allocations_map({"allocations_map": allocations})


def test_allocations_map_docstring_explains_endpoint_collision():
    doc = scope_profile_schema.__doc__

    assert "allocations_map" in doc
    assert "PUT /api/v1/oracle/scope/profiles/allocations" in doc
    assert "collide" in doc
    assert "No field named" in doc


@pytest.mark.parametrize(
    "bad,field,code",
    [
        ({"admin": 20, "vimalmenon": 30}, "completeautomate", "required"),
        (
            {"admin": 20, "vimalmenon": 30, "completeautomate": 50, "extra": 0},
            "extra",
            "unknown_field",
        ),
        (
            {"admin": 20.5, "vimalmenon": 30, "completeautomate": 49.5},
            "admin",
            "invalid_type",
        ),
        (
            {"admin": 5, "vimalmenon": 45, "completeautomate": 50},
            "admin",
            "invalid_value",
        ),
        (
            {"admin": True, "vimalmenon": 30, "completeautomate": 50},
            "admin",
            "invalid_type",
        ),
        (
            {"admin": -5, "vimalmenon": 30, "completeautomate": 50},
            "admin",
            "invalid_value",
        ),
        (
            {"admin": 0, "vimalmenon": 30, "completeautomate": 50},
            "admin",
            "invalid_value",
        ),
        (
            {"admin": 101, "vimalmenon": 30, "completeautomate": 50},
            "admin",
            "invalid_value",
        ),
        (
            {"admin": 20, "vimalmenon": 30, "completeautomate": 49},
            "allocations",
            "cross_field",
        ),
    ],
)
def test_validate_allocations_field_errors(bad, field, code):
    with pytest.raises(ProfileValidationError) as exc_info:
        validate_allocations(bad)

    assert exc_info.value.errors[0]["field"] == field
    assert exc_info.value.errors[0]["code"] == code


@pytest.mark.parametrize("current", [None, DEFAULT_ALLOCATIONS_MAP])
def test_validate_allocations_collects_every_field_error(current):
    with pytest.raises(ProfileValidationError) as exc_info:
        validate_allocations(
            {"admin": 5, "vimalmenon": 30, "completeautomate": 101}, current=current
        )

    assert exc_info.value.errors == [
        {
            "field": "admin",
            "code": "invalid_value",
            "message": "allocation for 'admin' must be at least 10",
        },
        {
            "field": "completeautomate",
            "code": "invalid_value",
            "message": "allocation for 'completeautomate' must be at most 100",
        },
    ]


def test_validate_allocations_rejects_non_map():
    with pytest.raises(ProfileValidationError) as exc_info:
        validate_allocations(["admin", 20])

    assert exc_info.value.errors[0]["field"] == "allocations"
    assert exc_info.value.errors[0]["code"] == "invalid_type"


def test_validate_allocations_accepts_valid_map():
    allocations = {"admin": 20, "vimalmenon": 30, "completeautomate": 50}
    assert validate_allocations(allocations) == allocations


@pytest.mark.parametrize(
    "proposed",
    [DEFAULT_ALLOCATIONS_MAP, {"admin": 30, "vimalmenon": 30, "completeautomate": 40}],
    ids=["unchanged", "ten-point-swing"],
)
def test_validate_allocations_accepts_valid_change_from_current(proposed):
    assert validate_allocations(proposed, current=DEFAULT_ALLOCATIONS_MAP) == proposed


def test_validate_allocations_rejects_below_minimum_with_current():
    current = {"admin": 10, "vimalmenon": 40, "completeautomate": 50}
    proposed = {"admin": 9, "vimalmenon": 41, "completeautomate": 50}

    with pytest.raises(ProfileValidationError) as exc_info:
        validate_allocations(proposed, current=current)

    assert exc_info.value.errors == [
        {
            "field": "admin",
            "code": "invalid_value",
            "message": "allocation for 'admin' must be at least 10",
        }
    ]
    detail = exc_info.value.to_detail()
    assert detail["field"] == "admin"
    assert detail["schema_version"] == SCOPE_PROFILE_SCHEMA_VERSION
    assert detail["errors"] == exc_info.value.errors
    assert "at least 10" in detail["message"]


def test_validate_allocations_rejects_swing_over_ten_points():
    proposed = {"admin": 31, "vimalmenon": 30, "completeautomate": 39}

    with pytest.raises(ProfileValidationError) as exc_info:
        validate_allocations(proposed, current=DEFAULT_ALLOCATIONS_MAP)

    detail = exc_info.value.to_detail()
    assert "may not change by more than 10 points" in detail["message"]
    assert detail["errors"] == exc_info.value.errors
    assert detail["errors"] == [
        {
            "field": name,
            "code": "cross_field",
            "message": (
                f"allocation for '{name}' may not change by more than 10 points "
                "(change is 11)"
            ),
        }
        for name in ("admin", "completeautomate")
    ]


def test_validate_allocations_rejects_bad_sum_with_current():
    proposed = {"admin": 20, "vimalmenon": 30, "completeautomate": 49}

    with pytest.raises(ProfileValidationError) as exc_info:
        validate_allocations(proposed, current=DEFAULT_ALLOCATIONS_MAP)

    assert exc_info.value.errors == [
        {
            "field": "allocations",
            "code": "cross_field",
            "message": "allocations must sum to exactly 100 (got 99)",
        }
    ]


@pytest.mark.parametrize(
    "stored_admin,code,message",
    [
        ({}, "required", "stored allocation for 'admin' is required"),
        (
            {"admin": "20"},
            "invalid_type",
            "stored allocation for 'admin' must be an integer",
        ),
    ],
)
def test_validate_allocations_rejects_invalid_stored_value(stored_admin, code, message):
    current = {"vimalmenon": 30, "completeautomate": 50, **stored_admin}

    with pytest.raises(ProfileValidationError) as exc_info:
        validate_allocations(DEFAULT_ALLOCATIONS_MAP, current=current)

    assert exc_info.value.to_detail()["errors"] == [
        {"field": "admin", "code": code, "message": message}
    ]


def test_create_profile_raises_structured_error_without_persisting():
    get_item, put_item = _store({"profiles": {}, "version": 1})
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        with pytest.raises(ProfileValidationError) as exc_info:
            asyncio.run(scope_profiles.create_profile("Bad Name"))

    put_item.assert_not_awaited()
    assert exc_info.value.errors[0]["field"] == "name"


def test_create_profile_rejects_overlap_with_snapshotted_scope():
    get_item, put_item = _store({"profiles": {}, "version": 1})
    scope = {
        "scope_text": "Current scope",
        "in_scope": ["platform"],
        "out_of_scope": ["finance"],
        "version": 3,
    }
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch("scope_profiles.get_scope", new=AsyncMock(return_value=scope)):
        with pytest.raises(ProfileValidationError) as exc_info:
            asyncio.run(
                scope_profiles.create_profile(
                    "snapshot", in_scope=["finance"], out_of_scope=None
                )
            )

    persisted_profiles = put_item.await_args.kwargs["profiles"]
    assert "snapshot" not in persisted_profiles
    assert exc_info.value.errors[0]["field"] == "out_of_scope"


def test_clone_profile_rejects_invalid_new_name_before_loading():
    get_item, put_item = _store(
        {"profiles": {"admin": {"name": "admin"}}, "version": 1}
    )
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        with pytest.raises(ProfileValidationError) as exc_info:
            asyncio.run(scope_profiles.clone_profile("admin", "Bad Clone"))

    get_item.assert_not_awaited()
    assert exc_info.value.errors[0]["field"] == "name"


def test_update_profile_rejects_overlapping_lists_without_persisting():
    stored = {
        "profiles": {
            "work": {
                "name": "work",
                "label": "Work",
                "scope_text": "Work scope",
                "in_scope": ["platform"],
                "out_of_scope": ["finance"],
                "created_at": "t0",
                "updated_at": "t0",
            }
        },
        "active_profile": "work",
        "version": 1,
    }
    get_item, put_item = _store(stored)
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        with pytest.raises(ProfileValidationError) as exc_info:
            asyncio.run(
                scope_profiles.update_profile("work", out_of_scope=["platform"])
            )

    put_item.assert_not_awaited()
    assert exc_info.value.errors[0]["field"] == "out_of_scope"
    assert exc_info.value.errors[0]["code"] == "cross_field"


def test_update_profile_rejects_blank_scope_text_field_level():
    stored = {
        "profiles": {
            "work": {
                "name": "work",
                "label": "Work",
                "scope_text": "Work scope",
                "in_scope": ["platform"],
                "out_of_scope": ["finance"],
            }
        },
        "version": 1,
    }
    get_item, put_item = _store(stored)
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        with pytest.raises(ProfileValidationError) as exc_info:
            asyncio.run(scope_profiles.update_profile("work", scope_text="   "))

    put_item.assert_not_awaited()
    assert exc_info.value.errors[0]["field"] == "scope_text"


def test_post_profile_missing_name_returns_field_level_422(client, admin_headers):
    resp = client.post(
        "/api/v1/oracle/scope/profiles", json={"label": "Work"}, headers=admin_headers
    )

    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["schema_version"] == 1
    assert detail["field"] == "name"
    assert detail["errors"][0] == {
        "field": "name",
        "code": "required",
        "message": "name is required",
    }


def test_post_profile_unknown_field_returns_field_level_422(client, admin_headers):
    resp = client.post(
        "/api/v1/oracle/scope/profiles",
        json={"name": "work", "bogus": True},
        headers=admin_headers,
    )

    assert resp.status_code == 422
    error = resp.json()["detail"]["errors"][0]
    assert error["field"] == "bogus"
    assert error["code"] == "unknown_field"
    assert error["message"] == "unknown field 'bogus'"


def test_post_profile_schema_error_returns_422_not_generic_400(client, admin_headers):
    resp = client.post(
        "/api/v1/oracle/scope/profiles",
        json={"name": "Bad Name"},
        headers=admin_headers,
    )

    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["errors"][0]["field"] == "name"
    assert detail["errors"][0]["code"] == "invalid_value"
    assert detail["schema_version"] == 1


def test_clone_route_invalid_name_returns_422_field_error(client, admin_headers):
    resp = client.post(
        "/api/v1/oracle/scope/profiles/admin/clone",
        json={"name": "Bad Clone"},
        headers=admin_headers,
    )

    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["field"] == "name"
    assert detail["errors"][0]["field"] == "name"


def test_clone_route_duplicate_keeps_legacy_400_detail(client, admin_headers):
    stored = {
        "profiles": {
            "admin": {"name": "admin"},
            "admin-copy": {"name": "admin-copy"},
        },
        "version": 1,
    }
    get_item, put_item = _store(stored)
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        resp = client.post(
            "/api/v1/oracle/scope/profiles/admin/clone",
            json={"name": "admin-copy"},
            headers=admin_headers,
        )

    assert resp.status_code == 400
    assert resp.json()["detail"] == {
        "field": "name",
        "message": "profile admin-copy already exists",
    }


def test_put_profile_overlap_returns_422_with_field_and_no_persist(
    client, admin_headers
):
    stored = {
        "profiles": {
            "work": {
                "name": "work",
                "label": "Work",
                "scope_text": "Work scope",
                "in_scope": ["platform"],
                "out_of_scope": ["finance"],
            }
        },
        "active_profile": "work",
        "version": 1,
    }
    get_item, put_item = _store(stored)
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        resp = client.put(
            "/api/v1/oracle/scope/profiles/work",
            json={"out_of_scope": ["Platform"]},
            headers=admin_headers,
        )

    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["field"] == "out_of_scope"
    assert detail["errors"][0]["code"] == "cross_field"
    put_item.assert_not_awaited()


def test_business_intent_create_update_list_round_trip(client, admin_headers):
    path = "/api/v1/oracle/scope/profiles"
    get_item, put_item = _store(
        {"profiles": {"admin": {"name": "admin"}}, "active_profile": "admin"}
    )
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ), patch("scope_profiles.record_profile_change", new=AsyncMock()):
        created = client.post(
            path,
            json={
                "name": "work",
                "scope_text": "Work scope",
                "in_scope": [],
                "out_of_scope": [],
                "business_intent": {
                    "product": " Console ",
                    "goals": ["Ship", "ship"],
                    "outcomes": None,
                },
            },
            headers=admin_headers,
        )
        updated = client.put(
            f"{path}/work",
            json={"business_intent": {"audience": " Operators "}},
            headers=admin_headers,
        )
        listed = client.get(path, headers=admin_headers)

    assert created.status_code == updated.status_code == listed.status_code == 200
    assert created.json()["business_intent"] == {
        "what": "Console",
        "audience": "",
        "goals": ["Ship"],
        "metrics": [],
    }
    assert updated.json()["business_intent"] == {
        "what": "",
        "audience": "Operators",
        "goals": [],
        "metrics": [],
    }
    profiles = {item["name"]: item for item in listed.json()["items"]}
    assert profiles["work"] == updated.json()
    assert (
        profiles["admin"]["business_intent"]
        == scope_profile_schema.DEFAULT_BUSINESS_INTENT
    )


@pytest.mark.parametrize(
    "intent,field,code",
    [
        ([], "business_intent", "invalid_type"),
        ({"extra": True}, "business_intent.extra", "unknown_field"),
        ({"what": "x" * 501}, "business_intent.what", "too_long"),
    ],
)
def test_post_profile_rejects_invalid_business_intent(
    client, admin_headers, intent, field, code
):
    response = client.post(
        "/api/v1/oracle/scope/profiles",
        json={"name": "work", "business_intent": intent},
        headers=admin_headers,
    )

    assert response.status_code == 422
    error = response.json()["detail"]["errors"][0]
    assert (error["field"], error["code"]) == (field, code)


def test_put_allocations_route_422_details_field_errors(client, admin_headers):
    get_item, put_item = _store(
        {"profiles": {"admin": {"name": "admin"}}, "version": 1}
    )
    with patch("scope_profiles.get_item", get_item), patch(
        "scope_profiles.put_item", put_item
    ):
        resp = client.put(
            "/api/v1/oracle/scope/profiles/allocations",
            json={"admin": "twenty", "vimalmenon": 30, "completeautomate": 50},
            headers=admin_headers,
        )

    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["schema_version"] == 1
    assert detail["errors"][0]["field"] == "admin"
    assert detail["errors"][0]["code"] == "invalid_type"
    put_item.assert_not_awaited()


def test_schema_route_returns_versioned_schema(client, admin_headers):
    resp = client.get("/api/v1/oracle/scope/profiles/schema", headers=admin_headers)

    assert resp.status_code == 200
    body = resp.json()
    assert body["version"] == SCOPE_PROFILE_SCHEMA_VERSION
    assert body["fields"]["name"]["pattern"] == scope_profile_schema.NAME_PATTERN
    assert "allocations" in body["fields"]["name"]["reserved"]
    assert body["fields"]["scope_text"]["max_length"] == 4000
    assert body["fields"]["business_intent"] == {
        "required": False,
        "type": "object",
        "fields": {
            "what": {"max_length": 500},
            "audience": {"max_length": 500},
            "goals": {"max_items": 20, "item_max_length": 200},
            "metrics": {"max_items": 20, "item_max_length": 200},
        },
    }
    assert body["cross_field"]


@pytest.fixture
def allocation_put_item():
    get_item, put_item = _store(
        {
            "profiles": {"admin": {"name": "admin"}},
            "allocations": {"admin": 20, "vimalmenon": 30, "completeautomate": 50},
            "active_profile": "admin",
            "version": 1,
        }
    )
    with patch("scope_profiles.get_item", new=get_item), patch(
        "scope_profiles.put_item", new=put_item
    ):
        yield put_item


def test_set_allocations_rejects_profile_below_minimum(allocation_put_item):
    proposed = {"admin": 9, "vimalmenon": 41, "completeautomate": 50}
    with pytest.raises(ProfileValidationError, match="at least 10") as exc_info:
        asyncio.run(scope_profiles.set_allocations(proposed))

    assert exc_info.value.errors[0]["field"] == "admin"
    assert exc_info.value.errors[0]["code"] == "invalid_value"
    allocation_put_item.assert_not_awaited()


def test_set_allocations_rejects_swing_over_limit(allocation_put_item):
    proposed = {"admin": 31, "vimalmenon": 30, "completeautomate": 39}
    with pytest.raises(ProfileValidationError, match="more than 10 points") as exc_info:
        asyncio.run(scope_profiles.set_allocations(proposed))

    fields = {error["field"] for error in exc_info.value.errors}
    assert fields == {"admin", "completeautomate"}
    allocation_put_item.assert_not_awaited()


def test_set_allocations_persists_new_map_on_happy_path(allocation_put_item):
    proposed = {"admin": 25, "vimalmenon": 30, "completeautomate": 45}
    with patch("scope_profiles.record_allocation_change", new_callable=AsyncMock):
        result = asyncio.run(scope_profiles.set_allocations(proposed))

    assert result == proposed
    allocation_put_item.assert_awaited_once()
    assert allocation_put_item.await_args.kwargs["allocations"] == proposed
    assert asyncio.run(scope_profiles.get_allocations()) == proposed


def test_stored_allocation_violations_returns_empty_without_stored_map():
    proposed = dict(DEFAULT_ALLOCATIONS_MAP)
    assert stored_allocation_violations(proposed, None) == []
    assert stored_allocation_violations(proposed, DEFAULT_ALLOCATIONS_MAP) == []


def test_stored_allocation_violations_reports_swing_identifying_profile_and_guardrail():
    proposed = {"admin": 31, "vimalmenon": 30, "completeautomate": 39}

    errors = stored_allocation_violations(proposed, DEFAULT_ALLOCATIONS_MAP)

    assert errors == [
        {
            "field": name,
            "code": "cross_field",
            "message": (
                f"allocation for '{name}' may not change by more than 10 points "
                "(change is 11)"
            ),
        }
        for name in ("admin", "completeautomate")
    ]


@pytest.mark.parametrize(
    "stored_admin,code,reason",
    [
        ({}, "required", "is required"),
        ({"admin": "20"}, "invalid_type", "must be an integer"),
        ({"admin": True}, "invalid_type", "must be an integer"),
    ],
)
def test_stored_allocation_violations_handles_missing_and_non_int_stored_values(
    stored_admin, code, reason
):
    proposed = dict(DEFAULT_ALLOCATIONS_MAP)
    current = {"vimalmenon": 30, "completeautomate": 50, **stored_admin}
    before_proposed, before_current = deepcopy((proposed, current))

    assert stored_allocation_violations(proposed, current) == [
        {
            "field": "admin",
            "code": code,
            "message": f"stored allocation for 'admin' {reason}",
        }
    ]
    assert proposed == before_proposed
    assert current == before_current


@pytest.mark.parametrize(
    "kwargs", [{}, {"current": DEFAULT_ALLOCATIONS_MAP}], ids=["omitted", "stored"]
)
def test_validate_allocations_below_minimum_rejected_with_and_without_current(kwargs):
    proposed = {"admin": 9, "vimalmenon": 41, "completeautomate": 50}

    with pytest.raises(ProfileValidationError) as exc_info:
        validate_allocations(proposed, **kwargs)

    assert exc_info.value.errors == [
        {
            "field": "admin",
            "code": "invalid_value",
            "message": "allocation for 'admin' must be at least 10",
        }
    ]


def test_validate_allocations_without_stored_map_preserves_range_and_sum_checks():
    assert validate_allocations(DEFAULT_ALLOCATIONS_MAP) == DEFAULT_ALLOCATIONS_MAP

    with pytest.raises(ProfileValidationError) as sum_error:
        validate_allocations({"admin": 20, "vimalmenon": 30, "completeautomate": 49})
    assert sum_error.value.errors == [
        {
            "field": "allocations",
            "code": "cross_field",
            "message": "allocations must sum to exactly 100 (got 99)",
        }
    ]

    with pytest.raises(ProfileValidationError) as range_error:
        validate_allocations({"admin": 101, "vimalmenon": 30, "completeautomate": 50})
    assert range_error.value.errors == [
        {
            "field": "admin",
            "code": "invalid_value",
            "message": "allocation for 'admin' must be at most 100",
        }
    ]


def test_validate_allocations_swing_error_messages_identify_profile_and_guardrail():
    proposed = {"admin": 31, "vimalmenon": 30, "completeautomate": 39}

    with pytest.raises(ProfileValidationError) as exc_info:
        validate_allocations(proposed, current=DEFAULT_ALLOCATIONS_MAP)

    assert exc_info.value.to_detail()["errors"] == [
        {
            "field": name,
            "code": "cross_field",
            "message": (
                f"allocation for '{name}' may not change by more than 10 points "
                "(change is 11)"
            ),
        }
        for name in ("admin", "completeautomate")
    ]
