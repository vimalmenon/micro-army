import asyncio
import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import agent_lessons_digest as digest
import po_status
import post_ship_verification as psv
import pytest
import vision_client

_REAL_CAPTURE_STORY_COMPLETION = psv.capture_story_completion


@pytest.fixture
def store():
    docs = {}

    async def get(app, id_):
        item = docs.get((app, id_))
        return dict(item) if item else None

    async def put(app, id_, **fields):
        docs[(app, id_)] = {"app": app, "id": id_, **fields}
        return docs[(app, id_)]

    with (
        patch.object(po_status, "get_item", AsyncMock(side_effect=get)),
        patch.object(po_status, "put_item", AsyncMock(side_effect=put)),
    ):
        yield docs


def _suggestion(**overrides):
    return {
        "id": "ux-1",
        "title": "Improve card spacing",
        "description": "Add breathing room to the dashboard cards",
        "profile": "admin",
        "screen": "Dashboard",
        "viewport": "desktop",
        "severity": "medium",
        "evidence_screenshot_ids": ["base-1"],
        "status": "accepted",
        "created_identifier": "COM-UX-1",
        "created_at": "2026-12-01T00:00:00Z",
        **overrides,
    }


def _baseline(**overrides):
    return {
        "id": "base-1",
        "name": "Dashboard",
        "scene": "Dashboard",
        "website": "admin",
        "viewport": "desktop",
        "source_url": "https://admin.test/dashboard",
        "created_at": "2026-12-01T00:00:00Z",
        "capture_status": "done",
        "url": "http://atlas/base.png",
        "s3_key": "images/base.png",
        **overrides,
    }


def _post(**overrides):
    return {
        "id": "post-1",
        "name": "post.png",
        "scene": "Dashboard",
        "website": "admin",
        "viewport": "desktop",
        "source_url": "https://admin.test/dashboard",
        "created_at": "2026-12-22T00:00:00Z",
        "capture_status": "done",
        "url": "http://atlas/post.png",
        "s3_key": "images/post.png",
        **overrides,
    }


def _seed(store, suggestion):
    store[(po_status.UX_SUGGESTIONS_APP, suggestion["id"])] = {
        "app": po_status.UX_SUGGESTIONS_APP,
        "id": suggestion["id"],
        **suggestion,
    }
    return store[(po_status.UX_SUGGESTIONS_APP, suggestion["id"])]


@pytest.mark.parametrize(
    ("profile", "website", "viewport"),
    [
        ("admin", "admin", "mobile"),
        ("completeautomate", "complete-automate", "tablet"),
        ("vimalmenon", "vimal-menon", "desktop"),
    ],
)
def test_recapture_trigger_and_verified_verdict_per_profile_screen_viewport(
    store, profile, website, viewport
):
    suggestion = _suggestion(profile=profile, viewport=viewport, screen="Dashboard")
    _seed(store, suggestion)
    baseline = _baseline(website=website, viewport=viewport, id="base-1")
    recapture = AsyncMock(return_value=_post(id="post-1", viewport=viewport))
    comparator = AsyncMock(
        return_value={"verdict": "verified", "reason": "spacing landed"}
    )
    outcome = AsyncMock()
    with patch.object(psv, "record_outcome", outcome):
        result = asyncio.run(
            psv.verify_suggestion(
                "ux-1",
                story_identifier="COM-UX-1",
                screenshots=[baseline],
                recapture=recapture,
                comparator=comparator,
                now="2026-12-22T00:00:00Z",
            )
        )

    recapture.assert_awaited_once_with(
        {
            "url": "https://admin.test/dashboard",
            "scene": "Dashboard",
            "website": website,
            "viewport": viewport,
            "scope": "screen",
        }
    )
    comparator.assert_awaited_once()
    assert result["status"] == result["verdict"] == "verified"
    assert result["evidence_capture_ids"] == ["base-1", "post-1"]
    assert result["baseline_capture_id"] == "base-1"
    assert result["post_capture_id"] == "post-1"
    stored = store[(po_status.UX_SUGGESTIONS_APP, "ux-1")]
    assert stored["verification_status"] == "verified"
    assert stored["verified"] is True
    assert stored["verification_evidence_capture_ids"] == ["base-1", "post-1"]
    assert stored["verification_baseline_capture_id"] == "base-1"
    assert stored["verification_post_capture_id"] == "post-1"
    assert stored["verification_story_id"] == "COM-UX-1"
    assert stored["verification"]["verdict"] == "verified"
    assert stored["verification"]["evidence_capture_ids"] == ["base-1", "post-1"]
    outcome.assert_awaited_once()
    kwargs = outcome.await_args.kwargs
    assert kwargs["agent_id"] == "ux-designer"
    assert kwargs["signal"] == "suggestion_verified"
    assert kwargs["details"]["verdict"] == "verified"
    assert kwargs["details"]["evidence_capture_ids"] == ["base-1", "post-1"]
    assert kwargs["details"]["profile"] == profile
    assert kwargs["details"]["screen"] == "Dashboard"
    assert kwargs["details"]["viewport"] == viewport


@pytest.mark.parametrize(
    ("comparator_result", "verdict", "signal"),
    [
        (
            {"verdict": "not_landed", "reason": "no change"},
            "not_landed",
            "suggestion_not_landed",
        ),
        (
            {"verdict": "inconclusive", "reason": "blur"},
            "inconclusive",
            "suggestion_inconclusive",
        ),
        ("not json", "inconclusive", "suggestion_inconclusive"),
    ],
)
def test_verdict_recording_variants(store, comparator_result, verdict, signal):
    _seed(store, _suggestion())
    outcome = AsyncMock()
    with patch.object(psv, "record_outcome", outcome):
        result = asyncio.run(
            psv.verify_suggestion(
                "ux-1",
                screenshots=[_baseline()],
                recapture=AsyncMock(return_value=_post()),
                comparator=AsyncMock(return_value=comparator_result),
            )
        )
    assert result["verdict"] == verdict
    stored = store[(po_status.UX_SUGGESTIONS_APP, "ux-1")]
    assert stored["verification_status"] == verdict
    assert stored["verified"] is (verdict == "verified")
    assert outcome.await_args.kwargs["signal"] == signal


def test_no_verification_without_baseline_capture(store):
    suggestion = _suggestion(evidence_screenshot_ids=["missing-evidence"])
    _seed(store, suggestion)
    recapture = AsyncMock()
    comparator = AsyncMock()
    outcome = AsyncMock()
    with (
        patch.object(psv, "record_outcome", outcome),
        patch.object(po_status, "put_item", wraps=po_status.put_item) as put,
    ):
        result = asyncio.run(
            psv.verify_suggestion(
                "ux-1",
                screenshots=[
                    _baseline(
                        id="other",
                        website="vimal-menon",
                        viewport="mobile",
                        scene="Other",
                    )
                ],
                recapture=recapture,
                comparator=comparator,
                get_screenshot_fn=AsyncMock(return_value=None),
            )
        )
    assert result["status"] == "skipped"
    assert result["verdict"] is None
    assert result["reason"] == "no_baseline_capture"
    assert result["evidence_capture_ids"] == []
    recapture.assert_not_awaited()
    comparator.assert_not_awaited()
    put.assert_not_awaited()
    outcome.assert_not_awaited()
    stored = store[(po_status.UX_SUGGESTIONS_APP, "ux-1")]
    assert stored.get("verification_status", "") == ""
    assert "verification" not in stored


def test_baseline_fallback_matches_profile_screen_viewport_and_latest(store):
    suggestion = _suggestion(
        profile="completeautomate",
        screen="Pricing",
        viewport="tablet",
        evidence_screenshot_ids=[],
    )
    _seed(store, suggestion)
    screenshots = [
        _baseline(
            id="old",
            website="complete-automate",
            scene="Pricing",
            viewport="tablet",
            source_url="https://completeautomate.com/pricing",
            created_at="2026-11-01T00:00:00Z",
        ),
        _baseline(
            id="new",
            website="complete-automate",
            scene="Pricing",
            viewport="tablet",
            source_url="https://completeautomate.com/pricing",
            created_at="2026-12-01T00:00:00Z",
        ),
        _baseline(
            id="wrong-viewport",
            website="complete-automate",
            scene="Pricing",
            viewport="desktop",
            source_url="https://completeautomate.com/pricing",
        ),
        _baseline(
            id="wrong-profile",
            website="admin",
            scene="Pricing",
            viewport="tablet",
            source_url="https://admin.test/pricing",
        ),
        _baseline(
            id="wrong-screen",
            website="complete-automate",
            scene="Home",
            viewport="tablet",
            source_url="https://completeautomate.com/home",
        ),
    ]
    recapture = AsyncMock(return_value=_post(id="post-2"))
    with patch.object(psv, "record_outcome", AsyncMock()):
        result = asyncio.run(
            psv.verify_suggestion(
                "ux-1",
                screenshots=screenshots,
                recapture=recapture,
                comparator=AsyncMock(
                    return_value={"verdict": "verified", "reason": "ok"}
                ),
                get_screenshot_fn=AsyncMock(),
            )
        )
    assert result["baseline_capture_id"] == "new"
    assert recapture.await_args.args[0] == {
        "url": "https://completeautomate.com/pricing",
        "scene": "Pricing",
        "website": "complete-automate",
        "viewport": "tablet",
        "scope": "screen",
    }


def test_evidence_baseline_fetched_when_not_in_list(store):
    _seed(store, _suggestion(evidence_screenshot_ids=["base-9"]))
    fetcher = AsyncMock(
        return_value=_baseline(
            id="base-9", source_url="https://admin.test/settings", scene="Dashboard"
        )
    )
    with patch.object(psv, "record_outcome", AsyncMock()):
        result = asyncio.run(
            psv.verify_suggestion(
                "ux-1",
                screenshots=[],
                get_screenshot_fn=fetcher,
                recapture=AsyncMock(return_value=_post(id="post-9")),
                comparator=AsyncMock(
                    return_value={"verdict": "not_landed", "reason": "unchanged"}
                ),
            )
        )
    fetcher.assert_awaited_once_with("base-9")
    assert result["baseline_capture_id"] == "base-9"
    assert result["evidence_capture_ids"] == ["base-9", "post-9"]


def test_recapture_failure_and_missing_capture_id_record_inconclusive(store):
    _seed(store, _suggestion())
    outcome = AsyncMock()
    with patch.object(psv, "record_outcome", outcome):
        failed = asyncio.run(
            psv.verify_suggestion(
                "ux-1",
                screenshots=[_baseline()],
                recapture=AsyncMock(side_effect=RuntimeError("argus unavailable")),
                comparator=AsyncMock(),
            )
        )
    assert failed["verdict"] == "inconclusive"
    assert "recapture failed" in failed["reason"]
    assert failed["evidence_capture_ids"] == ["base-1"]
    assert outcome.await_args.kwargs["signal"] == "suggestion_inconclusive"

    _seed(store, _suggestion(id="ux-2", evidence_screenshot_ids=["base-1"]))
    with patch.object(psv, "record_outcome", AsyncMock()):
        missing = asyncio.run(
            psv.verify_suggestion(
                "ux-2",
                screenshots=[_baseline()],
                recapture=AsyncMock(return_value={}),
                comparator=AsyncMock(),
            )
        )
    assert missing["verdict"] == "inconclusive"
    assert missing["reason"] == "recapture returned no capture id"
    assert missing["evidence_capture_ids"] == ["base-1"]


def test_pending_recapture_recorded_then_finalized_when_capture_arrives(store):
    _seed(store, _suggestion())
    outcome = AsyncMock()
    with patch.object(psv, "record_outcome", outcome):
        pending = asyncio.run(
            psv.verify_suggestion(
                "ux-1",
                story_identifier="COM-UX-1",
                screenshots=[_baseline()],
                recapture=AsyncMock(
                    return_value={
                        "id": "post-pending",
                        "capture_status": "pending",
                        "source_url": "https://admin.test/dashboard",
                    }
                ),
            )
        )
    assert pending["status"] == "pending"
    assert pending["verdict"] is None
    assert pending["evidence_capture_ids"] == ["base-1", "post-pending"]
    stored = store[(po_status.UX_SUGGESTIONS_APP, "ux-1")]
    assert stored["verification_status"] == "pending"
    assert stored["verification_post_capture_id"] == "post-pending"
    outcome.assert_not_awaited()

    fetch = AsyncMock(
        side_effect=lambda shot_id: (
            _baseline()
            if shot_id == "base-1"
            else _post(id="post-pending", capture_status="done")
        )
    )
    outcome2 = AsyncMock()
    comparator = AsyncMock(return_value={"verdict": "verified", "reason": "landed"})
    with patch.object(psv, "record_outcome", outcome2):
        finalized = asyncio.run(
            psv.finalize_pending_verifications(
                "post-pending",
                suggestions=[stored],
                get_screenshot_fn=fetch,
                comparator=comparator,
                now="2026-12-22T01:00:00Z",
            )
        )
    assert finalized["finalized"] == 1
    result = finalized["results"][0]
    assert result["verdict"] == "verified"
    assert result["evidence_capture_ids"] == ["base-1", "post-pending"]
    assert result["story_id"] == "COM-UX-1"
    final_stored = store[(po_status.UX_SUGGESTIONS_APP, "ux-1")]
    assert final_stored["verification_status"] == "verified"
    assert final_stored["verification"]["evidence_capture_ids"] == [
        "base-1",
        "post-pending",
    ]
    outcome2.assert_awaited_once()
    assert outcome2.await_args.kwargs["signal"] == "suggestion_verified"


def test_pending_finalize_waits_until_capture_done_and_ignores_non_pending(store):
    stored = {
        "id": "ux-1",
        "title": "T",
        "profile": "admin",
        "verification_status": "pending",
        "verification_baseline_capture_id": "base-1",
        "verification_post_capture_id": "post-1",
        "verification_evidence_capture_ids": ["base-1", "post-1"],
    }
    assert (
        asyncio.run(
            psv.finalize_pending_verification(
                stored,
                get_screenshot_fn=AsyncMock(
                    side_effect=[
                        _baseline(),
                        {"id": "post-1", "capture_status": "running"},
                    ]
                ),
            )
        )["status"]
        == "pending"
    )
    assert (
        asyncio.run(
            psv.finalize_pending_verification(
                {**stored, "verification_status": "verified"},
                get_screenshot_fn=AsyncMock(),
            )
        )
        is None
    )
    result = asyncio.run(
        psv.finalize_pending_verifications("nothing", suggestions=[stored])
    )
    assert result == {
        "post_capture_id": "nothing",
        "finalized": 0,
        "results": [],
    }
    assert asyncio.run(psv.finalize_pending_verifications(""))["finalized"] == 0


def test_compare_capture_images_uses_two_images_and_parses_verdict():
    fetcher = AsyncMock(side_effect=[b"before", b"after"])
    vision = AsyncMock(
        return_value='```json\n{"verdict": "not landed", "reason": "unchanged"}\n```'
    )
    result = asyncio.run(
        psv.compare_capture_images(
            _baseline(),
            _post(),
            _suggestion(),
            image_fetcher=fetcher,
            vision_fn=vision,
        )
    )
    assert result == {
        "verdict": "not_landed",
        "reason": "unchanged",
        "evidence_capture_ids": ["base-1", "post-1"],
    }
    urls, prompt = vision.await_args.args
    assert urls == [
        f"data:image/png;base64,{base64.b64encode(b'before').decode()}",
        f"data:image/png;base64,{base64.b64encode(b'after').decode()}",
    ]
    assert "Improve card spacing" in prompt
    assert "base-1" in prompt and "post-1" in prompt

    failed_fetch = asyncio.run(
        psv.compare_capture_images(
            _baseline(),
            _post(),
            _suggestion(),
            image_fetcher=AsyncMock(side_effect=RuntimeError("atlas down")),
            vision_fn=vision,
        )
    )
    assert failed_fetch["verdict"] == "inconclusive"
    assert failed_fetch["evidence_capture_ids"] == ["base-1", "post-1"]

    missing_bytes = asyncio.run(
        psv.compare_capture_images(
            _baseline(),
            _post(),
            _suggestion(),
            image_fetcher=AsyncMock(side_effect=[b"", b"after"]),
            vision_fn=vision,
        )
    )
    assert missing_bytes["reason"] == "baseline capture image unavailable"

    vision_error = asyncio.run(
        psv.compare_capture_images(
            _baseline(),
            _post(),
            _suggestion(),
            image_fetcher=AsyncMock(side_effect=[b"before", b"after"]),
            vision_fn=AsyncMock(side_effect=RuntimeError("vision down")),
        )
    )
    assert vision_error["verdict"] == "inconclusive"
    assert "comparison failed" in vision_error["reason"]


@pytest.mark.parametrize(
    ("raw", "verdict"),
    [
        ({"verdict": "verified"}, "verified"),
        ({"status": "not_landed"}, "not_landed"),
        ({"verdict": "landed"}, "verified"),
        ({"verdict": "what"}, "inconclusive"),
        ([], "inconclusive"),
        ("not json", "inconclusive"),
        ("", "inconclusive"),
    ],
)
def test_parse_comparison_response(raw, verdict):
    raw_text = raw if isinstance(raw, str) else json.dumps(raw)
    assert psv.parse_comparison_response(raw_text)["verdict"] == verdict


def test_verify_story_completion_filters_by_story_and_profile(store):
    _seed(store, _suggestion(id="already", verification_status="verified"))
    _seed(store, _suggestion(id="ux-target", evidence_screenshot_ids=["base-1"]))
    _seed(
        store,
        _suggestion(
            id="other-profile",
            profile="completeautomate",
            evidence_screenshot_ids=["base-1"],
        ),
    )
    _seed(
        store,
        _suggestion(
            id="other-story",
            created_identifier="COM-OTHER",
            evidence_screenshot_ids=["base-1"],
        ),
    )
    suggestions = [
        store[(po_status.UX_SUGGESTIONS_APP, "already")],
        store[(po_status.UX_SUGGESTIONS_APP, "ux-target")],
        store[(po_status.UX_SUGGESTIONS_APP, "other-profile")],
        store[(po_status.UX_SUGGESTIONS_APP, "other-story")],
    ]
    recapture = AsyncMock(return_value=_post(id="post-target"))
    with patch.object(psv, "record_outcome", AsyncMock()):
        summary = asyncio.run(
            psv.verify_story_completion(
                "COM-UX-1",
                profile="admin",
                suggestions=suggestions,
                screenshots=[_baseline()],
                recapture=recapture,
                comparator=AsyncMock(
                    return_value={"verdict": "verified", "reason": "landed"}
                ),
            )
        )
    assert summary["suggestions"] == 2
    assert summary["verified"] == 1
    assert summary["pending"] == 0
    statuses = {item["suggestion_id"]: item["status"] for item in summary["results"]}
    assert statuses == {"already": "skipped", "ux-target": "verified"}
    recapture.assert_awaited_once()


def test_baseline_cutoff_excludes_post_change_capture_and_reconcile_pending(store):
    suggestion = _suggestion(
        evidence_screenshot_ids=[], screen="Pricing", viewport="tablet"
    )
    _seed(store, suggestion)
    screenshots = [
        _baseline(
            id="pre",
            website="admin",
            scene="Pricing",
            viewport="tablet",
            source_url="https://admin.test/pricing",
            created_at="2026-11-20T00:00:00Z",
        ),
        _baseline(
            id="post-change",
            website="admin",
            scene="Pricing",
            viewport="tablet",
            source_url="https://admin.test/pricing",
            created_at="2026-12-10T00:00:00Z",
        ),
    ]
    recapture = AsyncMock(return_value=_post(id="post-2"))
    with patch.object(psv, "record_outcome", AsyncMock()):
        result = asyncio.run(
            psv.verify_suggestion(
                "ux-1",
                screenshots=screenshots,
                recapture=recapture,
                comparator=AsyncMock(
                    return_value={"verdict": "verified", "reason": "landed"}
                ),
            )
        )
    assert result["baseline_capture_id"] == "pre"

    pending_suggestion = {
        **_suggestion(id="ux-pending", evidence_screenshot_ids=["base-1"]),
        "verification_status": "pending",
        "verification_baseline_capture_id": "base-1",
        "verification_post_capture_id": "post-3",
        "verification_evidence_capture_ids": ["base-1", "post-3"],
    }
    _seed(store, pending_suggestion)
    fetch = AsyncMock(
        side_effect=lambda shot_id: (
            _baseline()
            if shot_id == "base-1"
            else _post(id="post-3", capture_status="done")
        )
    )
    outcome = AsyncMock()
    with patch.object(psv, "record_outcome", outcome):
        reconciled = asyncio.run(
            psv.reconcile_pending_verifications(
                suggestions=[pending_suggestion],
                get_screenshot_fn=fetch,
                comparator=AsyncMock(
                    return_value={"verdict": "verified", "reason": "landed"}
                ),
            )
        )
    assert reconciled["checked"] == 1
    assert reconciled["finalized"] == 1
    assert (
        store[(po_status.UX_SUGGESTIONS_APP, "ux-pending")]["verification_status"]
        == "verified"
    )
    outcome.assert_awaited_once()


def test_story_completion_hook_uses_story_profile_and_is_fail_soft(monkeypatch):
    monkeypatch.setattr(psv, "capture_story_completion", _REAL_CAPTURE_STORY_COMPLETION)
    with (
        patch.object(
            psv,
            "verify_story_completion",
            AsyncMock(return_value={"verified": 1}),
        ) as verify,
    ):
        result = asyncio.run(
            psv.capture_story_completion(
                "COM-UX-1", story={"labels": ["profile:admin", "ux"]}
            )
        )
    assert result == {"verified": 1}
    assert verify.await_args.kwargs["profile"] == "admin"
    assert verify.await_args.kwargs["story"]["labels"] == ["profile:admin", "ux"]

    with patch.object(
        psv, "verify_story_completion", AsyncMock(side_effect=RuntimeError("boom"))
    ):
        assert asyncio.run(psv.capture_story_completion("COM-UX-1")) is None


def test_normalize_and_record_verification_validation(store):
    _seed(store, _suggestion())
    with pytest.raises(ValueError, match="invalid verification verdict"):
        asyncio.run(po_status.record_suggestion_verification("ux-1", verdict="bogus"))
    updated = asyncio.run(
        po_status.record_suggestion_verification(
            "ux-1",
            verdict="verified",
            reason="ok",
            evidence_capture_ids=["b", "p", "b"],
            baseline_capture_id="b",
            post_capture_id="p",
            story_id="COM-UX-1",
            updated_at="2026-12-22T00:00:00Z",
        )
    )
    assert updated["verification_status"] == "verified"
    assert updated["verification_evidence_capture_ids"] == ["b", "p"]
    assert updated["verification"]["verdict"] == "verified"
    assert po_status.normalize_ux_suggestion(updated)["verified"] is True
    legacy = po_status.normalize_ux_suggestion(
        {
            "id": "legacy",
            "verification_status": "pending",
            "verification": {
                "verdict": "",
                "status": "pending",
                "evidence_capture_ids": "tail",
            },
        }
    )
    assert legacy["verification_status"] == "pending"
    assert legacy["verification_evidence_capture_ids"] == ["tail"]


def test_digest_weights_verified_outcomes_higher_than_unverified():
    verified = SimpleNamespace(
        id="o-verified",
        agent_id="ux-designer",
        source="ux-1",
        signal="suggestion_verified",
        story_id=None,
        timestamp="2026-12-22T00:00:00+00:00",
        evidence="verified spacing landed",
        details={"verdict": "verified"},
    )
    not_landed = SimpleNamespace(
        id="o-not-landed",
        agent_id="ux-designer",
        source="ux-2",
        signal="suggestion_not_landed",
        story_id=None,
        timestamp="2026-12-22T00:00:00+00:00",
        evidence="not landed",
        details={"verdict": "not_landed"},
    )
    unverified = SimpleNamespace(
        id="o-claim",
        agent_id="ux-designer",
        source="ux-3",
        signal="accepted",
        story_id="COM-1",
        timestamp="2026-12-22T00:00:00+00:00",
        evidence="claim",
        details={},
    )
    assert digest.outcome_weight(verified) == 3
    assert digest.outcome_weight(not_landed) == 2
    assert digest.outcome_weight(unverified) == 1
    rows = digest._outcome_rows([unverified, not_landed, verified])
    assert [row["outcome_id"] for row in rows] == [
        "o-verified",
        "o-not-landed",
        "o-claim",
    ]
    assert [row["weight"] for row in rows] == [3, 2, 1]
    prompt = digest._build_prompt("ux-designer", rows, [], 3)
    assert '"weight": 3' in prompt
    assert "prefer higher-weight" in prompt.lower()
    model = AsyncMock(
        return_value=json.dumps(
            [
                {
                    "text": "Give cards breathing room",
                    "source_outcome_id": "o-verified",
                    "evidence": "verified spacing landed",
                }
            ]
        )
    )
    with patch.object(digest, "generate_text", model):
        accepted, counts = asyncio.run(
            digest.generate_digest_lessons("ux-designer", [unverified, verified], [], 3)
        )
    assert counts["generated"] == 1
    assert accepted[0]["source_outcome_id"] == "o-verified"
    assert accepted[0]["provenance"]["weight"] == 3
    assert accepted[0]["provenance"]["verified"] is True


def test_vision_analyze_images_payload(monkeypatch):
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {"choices": [{"message": {"content": "ok"}}]}
    client = MagicMock()
    client.post = AsyncMock(return_value=response)
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = client
    monkeypatch.setattr(vision_client.httpx, "AsyncClient", factory)
    monkeypatch.setattr(vision_client, "_api_key", lambda: "key")
    raw = asyncio.run(
        vision_client.analyze_images(
            ["data:image/png;base64,YQ==", "data:image/png;base64,Yg=="], "compare"
        )
    )
    assert raw == "ok"
    payload = client.post.await_args.kwargs["json"]
    content = payload["messages"][0]["content"]
    assert [part["type"] for part in content] == [
        "image_url",
        "image_url",
        "text",
    ]
    assert content[2]["text"] == "compare"
    with pytest.raises(vision_client.VisionError, match="non-empty"):
        asyncio.run(vision_client.analyze_images([], "x"))
    with pytest.raises(vision_client.VisionError, match="non-empty string"):
        asyncio.run(vision_client.analyze_images([" "], "x"))
