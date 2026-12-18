import asyncio
import inspect
from datetime import date
from unittest.mock import patch

import main


async def _empty():
    return []


def test_build_retro_report_returns_metrics_block_and_bullets_list():
    with patch.object(main.mnemosyne_client, "get_backlog", new=_empty):
        result = asyncio.run(main.build_retro_report())

    assert isinstance(result, dict)
    assert isinstance(result["metrics"], dict)
    assert isinstance(result["bullets"], list)


def test_build_retro_report_uses_report_values_and_bullets():
    with (
        patch.object(main.mnemosyne_client, "get_issues", new=lambda: _empty()),
        patch.object(main.mnemosyne_client, "get_issue_history", new=lambda: _empty()),
        patch.object(main.mnemosyne_client, "get_issue_comments", new=_empty),
        patch.object(main.mnemosyne_client, "get_issue_timestamps", new=_empty),
        patch.object(
            main.retro,
            "build_retro_report",
            return_value={
                "day": "2026-12-18",
                "groomed": 4,
                "completed": 3,
                "no_data": False,
                "line": "",
                "bullets": ["Shipped COM-1", "CI green"],
            },
        ) as builder,
    ):
        result = asyncio.run(main.build_retro_report("2026-12-18"))

    assert result["day"] == "2026-12-18"
    assert result["metrics"] == {"groomed": 4, "completed": 3}
    assert result["bullets"] == ["Shipped COM-1", "CI green"]
    builder.assert_called_once_with(
        issues=[], history=[], comments=[], timestamps=[], day="2026-12-18"
    )


def test_build_retro_report_empty_data_defaults():
    with (
        patch.object(main.mnemosyne_client, "get_backlog", new=_empty),
        patch.object(
            main.retro,
            "build_retro_report",
            return_value={
                "day": "2026-12-18",
                "groomed": 0,
                "completed": 0,
                "no_data": True,
                "line": "no data",
            },
        ),
    ):
        result = asyncio.run(main.build_retro_report(date(2026, 12, 18)))

    assert result["metrics"] == {"groomed": 0, "completed": 0}
    assert result["bullets"] == []


def test_build_retro_report_has_type_annotations_and_docstring():
    helper = main.build_retro_report
    signature = inspect.signature(helper)

    assert inspect.iscoroutinefunction(helper)
    assert helper.__module__ == "main"
    assert helper.__doc__ and helper.__doc__.strip()
    assert signature.return_annotation is not inspect.Signature.empty
    assert all(
        parameter.annotation is not inspect.Parameter.empty
        for parameter in signature.parameters.values()
    )
