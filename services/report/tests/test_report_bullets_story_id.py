"""Tests for attaching story ids to extracted report bullets."""

from __future__ import annotations

from models import (
    NO_DATA_LINE,
    Report,
    attach_story_id,
    attach_story_ids,
    bullets_with_story_ids,
    extract_bullets_with_story_ids,
    resolve_report_bullets,
)


def test_attach_story_id_tags_every_bullet_with_a_non_empty_story_id():
    result = attach_story_id(["first", "second"], "COM-100")
    assert result == [
        {"story_id": "COM-100", "text": "first"},
        {"story_id": "COM-100", "text": "second"},
    ]
    assert all(
        isinstance(item["story_id"], str) and item["story_id"].strip()
        for item in result
    )


def test_attach_story_id_excludes_bullets_with_no_resolvable_story_id():
    assert attach_story_id(["bullets"], None) == []
    assert attach_story_id(["bullets"], "") == []
    assert attach_story_id(["bullets"], "   ") == []
    assert attach_story_id(["bullets"], False) == []
    assert attach_story_id(["bullets"], {"not": "an id"}) == []
    assert attach_story_id(["", "   ", None, 123], "COM-1") == []


def test_attach_story_id_accepts_dict_bullets_and_int_ids():
    assert attach_story_id(
        [
            {"text": "from dict"},
            {"body": "from body"},
            {"bullet": "from bullet"},
            {"line": "from line"},
        ],
        42,
    ) == [
        {"story_id": "42", "text": "from dict"},
        {"story_id": "42", "text": "from body"},
        {"story_id": "42", "text": "from bullet"},
        {"story_id": "42", "text": "from line"},
    ]


def test_extract_bullets_attaches_record_or_bullet_story_id_and_excludes_missing():
    records = [
        {
            "identifier": "COM-1",
            "bullets": ["plain", {"text": "from record id", "story_id": "COM-1"}],
        },
        {
            "story_id": "COM-2",
            "bullets": [{"text": "own id", "story_id": "COM-9"}],
        },
        {"issue_id": "COM-3", "bullets": "single string bullet"},
        {"id": "COM-4", "text": "text field bullet"},
        {"identifier": "", "bullets": ["orphan empty id"]},
        {"bullets": ["orphan no id"]},
        {"identifier": "COM-5", "bullets": [{"text": "no id on bullet fallback"}]},
        {"identifier": "COM-6", "bullets": [{"text": "", "story_id": "COM-6"}]},
        (7, "tuple bullet"),
        (None, "tuple orphan"),
    ]

    result = extract_bullets_with_story_ids(records)

    assert result == [
        {"story_id": "COM-1", "text": "plain"},
        {"story_id": "COM-1", "text": "from record id"},
        {"story_id": "COM-9", "text": "own id"},
        {"story_id": "COM-3", "text": "single string bullet"},
        {"story_id": "COM-4", "text": "text field bullet"},
        {"story_id": "COM-5", "text": "no id on bullet fallback"},
        {"story_id": "7", "text": "tuple bullet"},
    ]
    assert all(item["story_id"] for item in result)
    assert all("COM-0" not in item["story_id"] for item in result)
    assert extract_bullets_with_story_ids(
        {"identifier": "COM-8", "bullets": ["single"]}
    ) == [{"story_id": "COM-8", "text": "single"}]
    assert attach_story_ids([{"story_id": "COM-1", "items": ["a"]}]) == [
        {"story_id": "COM-1", "text": "a"}
    ]


def test_resolve_report_bullets_with_story_id_maps_and_excludes_unresolvable():
    assert resolve_report_bullets(["bullet"], comment_text="c", story_id="COM-1") == [
        {"story_id": "COM-1", "text": "bullet"}
    ]
    assert resolve_report_bullets(["bullet"], comment_text="c", story_id=None) == [
        "bullet"
    ]
    assert resolve_report_bullets(["bullet"], comment_text="c", story_id="") == []
    assert resolve_report_bullets(
        [], comment_text="", qa_verdict_text="", story_id="COM-2"
    ) == [{"story_id": "COM-2", "text": NO_DATA_LINE}]
    assert resolve_report_bullets([], comment_text="", qa_verdict_text="") == [
        NO_DATA_LINE
    ]
    assert bullets_with_story_ids(["b"], qa_verdict="pass", story_id="COM-3") == [
        {"story_id": "COM-3", "text": "b"}
    ]


def test_existing_report_bullets_contract_and_empty_defaults_are_preserved():
    assert Report().bullets == []
    assert Report(bullets=[]).bullets == []
    assert Report(bullets=["legacy bullet"]).bullets == ["legacy bullet"]
    structured = [{"story_id": "COM-1", "text": "tagged"}]
    assert Report(bullets=structured).bullets == structured
    report = Report()
    assert report.bullets == []
    assert "bullets" in Report.model_fields
