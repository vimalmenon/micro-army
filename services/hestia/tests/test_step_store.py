"""Tests for step_store.py (Clio-backed workflow step persistence)."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from sophia_models import RunbookParam, WorkflowStep
from step_store import (
    APP_PARTITION,
    STEP_SCHEMA_VERSION,
    _migrate_step,
    create_step,
    delete_step,
    get_step,
    list_steps,
    update_step,
    validate_ordering,
    validate_step,
    validate_steps,
)


class _Resp:
    def __init__(self, status_code, json_data=None, text=""):
        self.status_code = status_code
        self._json = json_data or {}
        self.text = text

    def json(self):
        return self._json


class TestCreateStep:
    def test_creates_step(self):
        mock_post = AsyncMock(return_value=_Resp(200))
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.post = mock_post
            item = asyncio.run(
                create_step(
                    "Research",
                    purpose="Find sources",
                    outputs=["sources"],
                    research_only=True,
                    order=2,
                )
            )

        assert item["name"] == "Research"
        assert item["purpose"] == "Find sources"
        assert item["outputs"] == ["sources"]
        assert item["research_only"] is True
        assert item["order"] == 2
        assert item["id"]
        assert item["created_at"] == item["updated_at"]
        assert mock_post.call_args.kwargs["json"]["app"] == APP_PARTITION

    def test_validates_as_workflow_step(self):
        mock_post = AsyncMock(return_value=_Resp(200))
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.post = mock_post
            item = asyncio.run(create_step("Research", purpose="Find sources"))

        assert WorkflowStep(**item).outputs == []

    def test_rejects_invalid_step(self):
        with patch("step_store._put", new=AsyncMock()) as mock_put:
            try:
                asyncio.run(create_step("Research"))
            except ValueError as exc:
                assert str(exc) == "purpose is required"
            else:
                assert False
            mock_put.assert_not_awaited()


class TestGetStep:
    def test_found(self):
        mock_get = AsyncMock(
            return_value=_Resp(200, {"item": {"id": "abc", "name": "Research"}})
        )
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            item = asyncio.run(get_step("abc"))

        assert item["name"] == "Research"

    def test_not_found(self):
        mock_get = AsyncMock(return_value=_Resp(404))
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            assert asyncio.run(get_step("nope")) is None


class TestListSteps:
    def test_sorts_by_order_then_name(self):
        items = [
            {"id": "1", "name": "Z", "order": 1},
            {"id": "2", "name": "B", "order": 1},
            {"id": "3", "name": "A", "order": 0},
        ]
        mock_post = AsyncMock(return_value=_Resp(200, {"items": items}))
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.post = mock_post
            result = asyncio.run(list_steps())

        assert [item["id"] for item in result] == ["3", "2", "1"]


class TestUpdateStep:
    def test_merges_fields_and_bumps_updated_at(self):
        old_timestamp = "2026-01-01T00:00:00+00:00"
        existing = {
            "app": APP_PARTITION,
            "id": "abc",
            "name": "Research",
            "purpose": "Find sources",
            "outputs": [],
            "research_only": False,
            "order": 1,
            "created_at": old_timestamp,
            "updated_at": old_timestamp,
        }
        mock_get = AsyncMock(return_value=_Resp(200, {"item": existing}))
        mock_post = AsyncMock(return_value=_Resp(200))

        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            cls.return_value.__aenter__.return_value.post = mock_post
            item = asyncio.run(update_step("abc", name="Write", order=2))

        assert item["name"] == "Write"
        assert item["purpose"] == "Find sources"
        assert item["order"] == 2
        assert item["updated_at"] != old_timestamp
        assert mock_post.call_args.kwargs["json"]["name"] == "Write"

    def test_rejects_invalid_merged_step(self):
        existing = {
            "app": APP_PARTITION,
            "id": "abc",
            "name": "Research",
            "purpose": "Find sources",
            "outputs": [],
            "research_only": False,
            "order": 1,
        }
        with patch("step_store.get_step", new=AsyncMock(return_value=existing)):
            try:
                asyncio.run(update_step("abc", purpose=" "))
            except ValueError as exc:
                assert str(exc) == "purpose is required"
            else:
                assert False


class TestValidation:
    def test_validate_step_accepts_params(self):
        assert (
            validate_step(
                _step(
                    "Research",
                    params=[
                        {"name": "env", "type": "string"},
                        {"name": "force", "type": "boolean"},
                    ],
                )
            )
            == []
        )

    def test_validate_step_flags_bad_param_type(self):
        assert (
            "param type must be one of boolean, enum, integer, string"
            in validate_step(_step("Research", params=[{"name": "env", "type": "bad"}]))
        )

    def test_validate_step_flags_empty_enum(self):
        assert "enum param requires a non-empty list of string values" in validate_step(
            _step("Research", params=[{"name": "env", "type": "enum", "enum": []}])
        )

    def test_validate_step_flags_non_list_params(self):
        assert "params must be a list" in validate_step(_step("Research", params="env"))

    def test_validate_step_accepts_rollback(self):
        assert (
            validate_step(_step("Research", rollback=[{"name": "Undo", "order": 0}]))
            == []
        )

    def test_validate_step_flags_missing_rollback_name(self):
        assert "rollback step name is required" in validate_step(
            _step("Research", rollback=[{"order": 0}])
        )

    def test_validate_step_flags_duplicate_rollback_order(self):
        assert "duplicate rollback order 0: Undo, Undo again" in validate_step(
            _step(
                "Research",
                rollback=[
                    {"name": "Undo", "order": 0},
                    {"name": "Undo again", "order": 0},
                ],
            )
        )

    def test_validate_step(self):
        assert (
            validate_step(
                {
                    "name": "Research",
                    "purpose": "Find sources",
                    "outputs": ["sources"],
                    "research_only": False,
                }
            )
            == []
        )
        assert "purpose is required" in validate_step(
            {
                "name": "Research",
                "purpose": " ",
                "outputs": [],
                "research_only": False,
            }
        )
        assert "outputs entries must be non-empty strings" in validate_step(
            {
                "name": "Research",
                "purpose": "Find sources",
                "outputs": [" "],
                "research_only": False,
            }
        )
        assert "research_only must be a boolean" in validate_step(
            {
                "name": "Research",
                "purpose": "Find sources",
                "outputs": [],
                "research_only": "false",
            }
        )

    def test_validate_steps_splits_valid_and_invalid(self):
        valid, invalid = validate_steps(
            [
                {
                    "name": "Research",
                    "purpose": "Find sources",
                    "outputs": [],
                    "research_only": False,
                },
                {
                    "name": "Write",
                    "purpose": "",
                    "outputs": [],
                    "research_only": False,
                },
            ]
        )
        assert [step["name"] for step in valid] == ["Research"]
        assert [step["name"] for step in invalid] == ["Write"]
        assert invalid[0]["errors"] == ["purpose is required"]


class TestParamTypeConstraints:
    def test_runbook_param_rejects_unknown_type(self):
        with pytest.raises(ValidationError):
            RunbookParam(name="x", type="banana")

    def test_runbook_param_rejects_invalid_integer_default(self):
        with pytest.raises(ValidationError):
            RunbookParam(name="x", type="integer", default="abc")

    def test_runbook_param_rejects_invalid_boolean_default(self):
        with pytest.raises(ValidationError):
            RunbookParam(name="x", type="boolean", default="yes")

    def test_runbook_param_rejects_invalid_string_default(self):
        with pytest.raises(ValidationError):
            RunbookParam(name="x", type="string", default=123)

    def test_runbook_param_rejects_invalid_enum_default(self):
        with pytest.raises(ValidationError):
            RunbookParam(name="x", type="enum", enum=["a", "b"], default="c")

    def test_runbook_param_rejects_empty_enum(self):
        with pytest.raises(ValidationError):
            RunbookParam(name="x", type="enum", enum=[])

    def test_runbook_param_accepts_valid_defaults(self):
        assert RunbookParam(name="x", type="integer", default=3).default == 3
        assert RunbookParam(name="x", type="boolean", default=True).default is True
        assert (
            RunbookParam(name="x", type="enum", enum=["a"], default="a").default == "a"
        )

    def test_validate_step_rejects_invalid_integer_default(self):
        assert "param default must be an integer" in validate_step(
            _step("R", params=[{"name": "count", "type": "integer", "default": "abc"}])
        )

    def test_validate_step_rejects_invalid_boolean_default(self):
        assert "param default must be a boolean" in validate_step(
            _step("R", params=[{"name": "flag", "type": "boolean", "default": "yes"}])
        )

    def test_validate_step_rejects_invalid_string_default(self):
        assert "param default must be a string" in validate_step(
            _step("R", params=[{"name": "t", "type": "string", "default": 123}])
        )

    def test_validate_step_rejects_invalid_enum_default(self):
        assert "enum param default must be one of the enum values" in validate_step(
            _step(
                "R",
                params=[{"name": "e", "type": "enum", "enum": ["a"], "default": "b"}],
            )
        )

    def test_validate_step_accepts_valid_integer_default(self):
        assert (
            validate_step(
                _step("R", params=[{"name": "count", "type": "integer", "default": 3}])
            )
            == []
        )


class TestDeleteStep:
    def test_returns_true(self):
        mock_delete = AsyncMock(return_value=_Resp(200))
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.delete = mock_delete
            assert asyncio.run(delete_step("abc")) is True

    def test_returns_false_on_not_found(self):
        mock_delete = AsyncMock(return_value=_Resp(404))
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.delete = mock_delete
            assert asyncio.run(delete_step("abc")) is False


def _step(
    name, order: object = 0, purpose="p", outputs=None, research_only=False, **extra
):
    d = {
        "name": name,
        "purpose": purpose,
        "outputs": outputs if outputs is not None else [],
        "research_only": research_only,
        "order": order,
    }
    d.update(extra)
    return d


class TestOrderingValidation:
    def test_valid_order_passes(self):
        for order in [0, 1, 5]:
            assert validate_step(_step("A", order=order)) == []

    def test_missing_order_defaults_zero_valid(self):
        step = _step("A")
        step.pop("order")
        assert validate_step(step) == []

    def test_negative_order_rejected(self):
        assert "order must be a non-negative integer" in validate_step(
            _step("A", order=-1)
        )

    def test_nonint_order_rejected(self):
        assert "order must be a non-negative integer" in validate_step(
            _step("A", order="2")
        )
        assert "order must be a non-negative integer" in validate_step(
            _step("A", order=2.5)
        )

    def test_bool_order_rejected(self):
        assert "order must be a non-negative integer" in validate_step(
            _step("A", order=True)
        )

    def test_validate_ordering_no_duplicates(self):
        assert validate_ordering([_step("A", 0), _step("B", 1), _step("C", 5)]) == []

    def test_validate_ordering_detects_duplicate(self):
        assert validate_ordering([_step("A", 1), _step("B", 1), _step("C", 0)]) == [
            "duplicate order 1: A, B"
        ]

    def test_validate_ordering_multiple_duplicates_sorted(self):
        assert validate_ordering(
            [
                _step("A", 0),
                _step("B", 0),
                _step("C", 2),
                _step("D", 2),
                _step("E", 1),
            ]
        ) == ["duplicate order 0: A, B", "duplicate order 2: C, D"]

    def test_validate_ordering_skips_invalid_steps(self):
        assert validate_ordering([_step("A", 0), _step("B", 0, purpose="")]) == []

    def test_validate_ordering_default_missing_order(self):
        x = _step("X")
        y = _step("Y")
        x.pop("order")
        y.pop("order")
        assert validate_ordering([x, y]) == ["duplicate order 0: X, Y"]


class TestSchemaVersioning:
    def test_migrate_step_backfills_version(self):
        assert _migrate_step({"name": "A"})["schema_version"] == 1

    def test_migrate_step_preserves_existing_version(self):
        assert _migrate_step({"name": "A", "schema_version": 1})["schema_version"] == 1

    def test_migrate_step_coerces_bad_version(self):
        assert _migrate_step({"schema_version": "x"})["schema_version"] == 1
        assert _migrate_step({"schema_version": None})["schema_version"] == 1

    def test_migrate_step_non_dict(self):
        assert _migrate_step(None) is None
        assert _migrate_step("x") == "x"

    def test_create_step_sets_schema_version(self):
        with patch("step_store._put", new=AsyncMock()):
            item = asyncio.run(create_step("R", purpose="p"))

        assert item["schema_version"] == STEP_SCHEMA_VERSION

    def test_create_step_persists_params_and_rollback(self):
        params = [{"name": "env", "type": "string"}]
        rollback = [{"name": "Undo", "order": 0}]

        with patch("step_store._put", new=AsyncMock()):
            item = asyncio.run(
                create_step("R", purpose="p", params=params, rollback=rollback)
            )

        assert item["params"] == params
        assert item["rollback"] == rollback
        assert WorkflowStep(**item).params[0].name == "env"
        assert WorkflowStep(**item).rollback[0].name == "Undo"

    def test_get_step_migrates(self):
        mock_get = AsyncMock(
            return_value=_Resp(
                200,
                {"item": {"id": "a", "name": "R", "purpose": "p"}},
            )
        )
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.get = mock_get
            item = asyncio.run(get_step("a"))

        assert item["schema_version"] == 1

    def test_list_steps_migrates(self):
        mock_post = AsyncMock(
            return_value=_Resp(
                200,
                {
                    "items": [
                        {"id": "a", "name": "R"},
                        {"id": "b", "name": "W"},
                    ]
                },
            )
        )
        with patch("step_store.httpx.AsyncClient") as cls:
            cls.return_value.__aenter__.return_value.post = mock_post
            items = asyncio.run(list_steps())

        assert all(item["schema_version"] == 1 for item in items)
