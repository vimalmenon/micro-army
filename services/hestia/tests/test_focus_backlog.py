import inspect

import sophia_routes


def test_build_focus_backlog_is_typed_documented_module_level_helper():
    helper = sophia_routes.build_focus_backlog

    assert callable(helper)
    assert inspect.signature(helper).return_annotation is not inspect.Signature.empty
    assert inspect.getdoc(helper)


def test_build_focus_backlog_preserves_focus_first_order_and_caps_at_20():
    identifiers = ["COM-9", "COM-3", "COM-1"] + [
        f"COM-{number}" for number in range(25, 3, -1)
    ]
    stories = [
        {"identifier": identifier, "title": f"Story {identifier}", "priority": 2}
        for identifier in identifiers
    ]

    for size, expected_size in ((25, 20), (20, 20), (3, 3)):
        result = {"backlog": stories[:size]}
        payload = sophia_routes.build_focus_backlog(result)

        assert len(payload["backlog"]) == expected_size
        assert payload["backlog"] == result["backlog"][:expected_size]


def test_build_focus_backlog_normalises_fields_to_snake_case_and_preserves_metadata():
    recommendation = {"identifier": "COM-1", "analysisTruncated": True}
    result = {
        "backlog": [
            {
                "identifier": "COM-1",
                "title": "T",
                "analysisTruncated": True,
                "agent": "mac2",
                "SomeField": {"nestedKey": 1},
            }
        ],
        "recommendation": recommendation,
        "focusMapped": True,
        "totalAvailable": 25,
        "backlogTruncated": True,
        "pickReason": "focus",
        "allocation_weighted": False,
        "readyOnly": True,
        "sequencingConflict": None,
    }

    assert sophia_routes.build_focus_backlog(result) == {
        "backlog": [
            {
                "identifier": "COM-1",
                "title": "T",
                "analysis_truncated": True,
                "agent": "mac2",
                "some_field": {"nestedKey": 1},
            }
        ],
        "recommendation": recommendation,
        "focus_mapped": True,
        "total_available": 25,
        "backlog_truncated": True,
        "pick_reason": "focus",
        "allocation_weighted": False,
        "ready_only": True,
        "sequencing_conflict": None,
    }


def test_build_focus_backlog_handles_empty_and_invalid_results():
    for result in ({}, {"backlog": None}, {"backlog": "bad"}, None):
        assert sophia_routes.build_focus_backlog(result) == {"backlog": []}

    story = {"identifier": "COM-1"}
    assert sophia_routes.build_focus_backlog({"backlog": [None, story, "bad"]}) == {
        "backlog": [story]
    }
