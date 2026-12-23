import asyncio
import json
import logging
import os
import tempfile
from unittest.mock import AsyncMock, patch

import pytest
from code_analysis import (
    CODE_ANALYSIS_QUERY_TIMEOUT,
    _gather_code_signals,
    _grep_repos,
    _is_duplicate,
    _keywords,
    _parse_analysis,
    _parse_review,
    _parse_suggestions,
    accept_suggestion,
    analysis_for_story,
    analysis_line,
    analyze_story,
    dismiss_suggestion,
    get_analysis,
    has_quantified_planning_benefit,
    list_analyses,
    review_story,
    suggest_improvement_stories,
)


def test_keywords_strips_stopwords_and_short_tokens():
    keywords = _keywords("Add a new code-analysis agent so the PO can focus")

    assert "add" in keywords
    assert "code-analysis" in keywords
    assert "agent" in keywords
    assert "the" not in keywords
    assert "so" not in keywords
    assert "can" not in keywords


def test_parse_analysis_strips_json_fences():
    raw = (
        '```json\n{"affected_files": ["app.py"], '
        '"risk": "low", "effort": "S", "notes": "small"}\n```'
    )

    assert _parse_analysis(raw) == {
        "affected_files": ["app.py"],
        "risk": "low",
        "effort": "S",
        "notes": "small",
        "standards": [],
    }


def test_parse_analysis_defaults_on_non_json():
    raw = "not json"

    assert _parse_analysis(raw) == {
        "affected_files": [],
        "risk": "medium",
        "effort": "M",
        "notes": raw,
        "standards": [],
    }


def test_parse_analysis_tolerates_missing_effort():
    raw = '{"affected_files": ["app.py"], "risk": "low", "notes": "small"}'

    assert _parse_analysis(raw) == {
        "affected_files": ["app.py"],
        "risk": "low",
        "effort": "M",
        "notes": "small",
        "standards": [],
    }


def test_analyze_story_without_repo_marks_code_uninspected():
    with (
        patch(
            "code_analysis.issue_client.get_issue",
            new=AsyncMock(
                return_value={
                    "identifier": "COM-1",
                    "title": "Fix login",
                    "description": "login broken",
                }
            ),
        ),
        patch(
            "code_analysis.pythia_client.generate_text",
            new=AsyncMock(
                return_value=(
                    '{"affected_files": ["auth.py"], "risk": "high", '
                    '"effort": "M", "notes": "review"}'
                )
            ),
        ),
        patch("code_analysis.put_item", new=AsyncMock()),
        patch("code_analysis._append_knowledge", new=AsyncMock()) as append_knowledge,
    ):
        result = asyncio.run(analyze_story("COM-1"))

    assert result["identifier"] == "COM-1"
    assert result["risk"] == "high"
    assert result["affected_files"] == ["auth.py"]
    assert result["code_inspected"] is False
    append_knowledge.assert_awaited_once()


@pytest.mark.parametrize("checkout_present", [False, True])
def test_analyze_story_distinguishes_empty_cache_from_zero_hits(checkout_present):
    with (
        tempfile.TemporaryDirectory() as cache_dir,
        patch("code_analysis.settings.code_analysis_cache_dir", cache_dir),
        patch(
            "code_analysis.issue_client.get_issue",
            new=AsyncMock(
                return_value={
                    "identifier": "COM-1",
                    "title": "Fix login",
                    "description": "login broken",
                }
            ),
        ),
        patch(
            "code_analysis.pythia_client.generate_text",
            new=AsyncMock(
                return_value=(
                    '{"affected_files": [], "risk": "medium", '
                    '"effort": "M", "notes": "cache unavailable"}'
                )
            ),
        ) as generate_text,
        patch("code_analysis.put_item", new=AsyncMock()),
        patch("code_analysis._append_knowledge", new=AsyncMock()),
    ):
        if checkout_present:
            repo = os.path.join(cache_dir, "micro-army")
            os.makedirs(repo)
            with open(os.path.join(repo, "sample.py"), "w") as f:
                f.write("def hello(): pass\n")
        result = asyncio.run(analyze_story("COM-1"))

    assert result["code_inspected"] is checkout_present
    expected = (
        "(no matching code found)"
        if checkout_present
        else f"(code-analysis clone cache empty or unavailable at {cache_dir}; "
        "set CODE_ANALYSIS_CACHE_DIR to an emptyDir-backed repo checkout)"
    )
    assert expected in generate_text.await_args.args[0]


def test_analyze_story_with_repo_context_marks_code_inspected():
    with (
        patch(
            "code_analysis.issue_client.get_issue",
            new=AsyncMock(
                return_value={"title": "Fix login", "description": "login broken"}
            ),
        ),
        patch(
            "code_analysis.pythia_client.generate_text",
            new=AsyncMock(
                return_value=(
                    '{"affected_files": [], "risk": "medium", '
                    '"effort": "M", "notes": "ok"}'
                )
            ),
        ),
        patch("code_analysis.put_item", new=AsyncMock()),
        patch("code_analysis._append_knowledge", new=AsyncMock()),
    ):
        result = asyncio.run(analyze_story("COM-1", repo_context="a.py: def login()"))

    assert result["code_inspected"] is True


def test_get_analysis_returns_stored_dict():
    stored = {"identifier": "COM-1", "risk": "low"}

    with patch(
        "code_analysis.get_item",
        new=AsyncMock(return_value={"analysis": stored}),
    ):
        assert asyncio.run(get_analysis("COM-1")) == stored


def test_get_analysis_returns_none_when_missing():
    with patch("code_analysis.get_item", new=AsyncMock(return_value=None)):
        assert asyncio.run(get_analysis("COM-1")) is None


def test_list_analyses_maps_stored_items():
    query_mock = AsyncMock(
        return_value=[
            {"id": "COM-1", "analysis": {"risk": "low"}},
            {"id": "COM-2", "analysis": {"risk": "high"}},
        ]
    )
    with patch("code_analysis.query_items", new=query_mock):
        assert asyncio.run(list_analyses()) == [
            {"identifier": "COM-1", "risk": "low"},
            {"identifier": "COM-2", "risk": "high"},
        ]
    query_mock.assert_awaited_once_with(
        "code-analysis", timeout=CODE_ANALYSIS_QUERY_TIMEOUT
    )
    assert CODE_ANALYSIS_QUERY_TIMEOUT > 18.7


def test_list_analyses_returns_com_6682_after_analyze_story():
    story = {"title": "Update grooming", "description": "Include stored analyses"}
    generated = {
        "affected_files": [f"f{i}.py" for i in range(10)],
        "risk": "medium",
        "effort": "M",
        "notes": "mocked",
    }
    stored = {}

    async def fake_put(app, id_, **fields):
        stored["item"] = {"app": app, "id": id_, **fields}
        return stored["item"]

    query_mock = AsyncMock(side_effect=lambda *a, **k: [stored["item"]])

    async def analyze_and_list():
        await analyze_story("COM-6682", repo_context="mocked repo context")
        return await list_analyses()

    with (
        patch(
            "code_analysis.issue_client.get_issue", new=AsyncMock(return_value=story)
        ),
        patch(
            "code_analysis.pythia_client.generate_text",
            new=AsyncMock(return_value=json.dumps(generated)),
        ),
        patch("code_analysis.get_article", new=AsyncMock(return_value={})),
        patch("code_analysis.put_item", new=AsyncMock(side_effect=fake_put)),
        patch("code_analysis._append_knowledge", new=AsyncMock()),
        patch("code_analysis.query_items", new=query_mock),
    ):
        analyses = asyncio.run(analyze_and_list())

    assert analyses == [
        {
            "identifier": "COM-6682",
            "title": story["title"],
            **generated,
            "standards": [],
            "code_inspected": True,
        }
    ]
    query_mock.assert_awaited_once_with(
        "code-analysis", timeout=CODE_ANALYSIS_QUERY_TIMEOUT
    )


def test_analysis_line_empty_when_unavailable():
    assert analysis_line(None) == ""


def test_analysis_line_summarizes_code_cost():
    assert (
        analysis_line(
            {"affected_files": ["a.py", "b.py"], "risk": "low", "effort": "S"}
        )
        == "2 files / low risk / S effort"
    )


def test_analysis_for_story_uses_cached_analysis():
    cached = {"affected_files": ["a.py"], "risk": "low", "effort": "S"}
    with (
        patch("code_analysis.get_analysis", new=AsyncMock(return_value=cached)),
        patch("code_analysis.analyze_story", new=AsyncMock()) as analyze,
    ):
        assert asyncio.run(analysis_for_story({"identifier": "COM-1"})) == cached
    analyze.assert_not_awaited()


def test_analysis_for_story_analyzes_when_cache_missing():
    result = {"affected_files": ["a.py"], "risk": "low", "effort": "S"}
    with (
        patch("code_analysis.get_analysis", new=AsyncMock(return_value=None)),
        patch("code_analysis.analyze_story", new=AsyncMock(return_value=result)),
    ):
        assert asyncio.run(analysis_for_story({"identifier": "COM-1"})) == result


def test_analysis_for_story_fails_soft():
    with patch(
        "code_analysis.get_analysis",
        new=AsyncMock(side_effect=Exception("boom")),
    ):
        assert asyncio.run(analysis_for_story({"identifier": "COM-1"})) is None


def test_parse_suggestions_strips_fences():
    raw = '```json\n[{"title": "Improve auth"}]\n```'

    assert _parse_suggestions(raw) == [{"title": "Improve auth"}]


def test_parse_suggestions_returns_empty_on_non_json():
    assert _parse_suggestions("not json") == []


def test_is_duplicate_matches_exact_and_high_overlap_titles():
    backlog = [
        {"title": "Improve Authentication Error Handling"},
        {"title": "Add user audit logging"},
    ]

    assert _is_duplicate("improve authentication error handling", backlog) is True
    assert _is_duplicate("Improve authentication logging", backlog) is True
    assert _is_duplicate("Build deployment dashboard", backlog) is False


def test_suggest_improvement_stories_returns_persisted_non_duplicates():
    generated = (
        '[{"title":"Improve authentication error handling",'
        '"description":"Improve auth errors","affected_files":["auth.py"],'
        '"risk":"low","effort":"S","rationale":"Repeated handling pattern",'
        '"priority_suggestion":3},'
        '{"title":"Build deployment dashboard","description":"Add dashboard",'
        '"affected_files":["dashboard.tsx"],"risk":"medium","effort":"M",'
        '"rationale":"Improve visibility","priority_suggestion":4,'
        '"planning_benefit":"clearer roadmap visibility"}]'
    )

    with (
        patch(
            "code_analysis.get_article",
            new=AsyncMock(return_value={"content": "Use typed interfaces."}),
        ),
        patch(
            "code_analysis._gather_code_signals",
            new=AsyncMock(return_value="micro-army: src/auth.py:10"),
        ),
        patch(
            "code_analysis.pythia_client.generate_text",
            new=AsyncMock(return_value=generated),
        ),
        patch(
            "code_analysis.issue_client.get_backlog",
            new=AsyncMock(
                return_value=[{"title": "Improve authentication error handling"}]
            ),
        ),
        patch("code_analysis.put_item", new=AsyncMock()) as put_item,
    ):
        result = asyncio.run(suggest_improvement_stories(limit=5))

    assert len(result) == 1
    assert result[0]["title"] == "Build deployment dashboard"
    assert result[0]["planning_benefit"] == "clearer roadmap visibility"
    put_item.assert_awaited_once()
    assert put_item.await_args.args[1] == result[0]["id"]


def test_suggest_improvement_stories_returns_pending_proposal_if_persist_fails(
    caplog,
):
    generated = (
        '[{"title":"Simplify failure triage","description":"Group duplicate alerts",'
        '"planning_benefit":"Reduce triage steps from 10 to 5",'
        '"affected_files":["src/x.py"],"risk":"low","effort":"S",'
        '"rationale":"Duplicate alerts obscure failures","priority_suggestion":3}]'
    )

    with (
        patch(
            "code_analysis.get_article",
            new=AsyncMock(return_value={"content": "standards"}),
        ),
        patch(
            "code_analysis._gather_code_signals",
            new=AsyncMock(return_value="micro-army: src/x.py:1"),
        ),
        patch(
            "code_analysis.pythia_client.generate_text",
            new=AsyncMock(return_value=generated),
        ),
        patch("code_analysis.issue_client.get_backlog", new=AsyncMock(return_value=[])),
        patch(
            "code_analysis.put_item", new=AsyncMock(side_effect=Exception("clio down"))
        ) as put_item,
        caplog.at_level(logging.WARNING),
    ):
        result = asyncio.run(suggest_improvement_stories(limit=1))

    (proposal,) = result
    assert proposal["title"] == "Simplify failure triage"
    assert proposal["status"] == "pending"
    put_item.assert_awaited_once()
    assert "could not store Apollo suggestion" in caplog.text


def test_accept_suggestion_creates_story_and_marks_accepted():
    item = {
        "app": "code-suggestions",
        "id": "cs-123",
        "title": "Improve authentication",
        "description": "Improve auth flow",
        "affected_files": ["auth.py"],
        "risk": "low",
        "effort": "S",
        "rationale": "Repeated complexity",
        "priority_suggestion": 2,
        "status": "pending",
        "created_at": "2026-01-01T00:00:00+00:00",
        "created_identifier": None,
    }

    with (
        patch("code_analysis.get_item", new=AsyncMock(return_value=item)),
        patch("code_analysis.put_item", new=AsyncMock()) as put_item,
        patch(
            "po.create_story",
            new=AsyncMock(
                return_value={"identifier": "COM-42", "url": "https://linear/COM-42"}
            ),
        ),
    ):
        result = asyncio.run(accept_suggestion("cs-123"))

    assert result == {
        "identifier": "COM-42",
        "url": "https://linear/COM-42",
        "suggestion_id": "cs-123",
    }
    stored = put_item.await_args.kwargs
    assert stored["status"] == "accepted"
    assert stored["created_identifier"] == "COM-42"


def test_accept_suggestion_includes_planning_benefit():
    item = {
        "app": "code-suggestions",
        "id": "cs-123",
        "title": "Improve authentication",
        "description": "Improve auth flow",
        "planning_benefit": "cuts triage steps from 10 to 5",
        "priority_suggestion": 2,
        "status": "pending",
    }
    create_story = AsyncMock(
        return_value={"identifier": "COM-42", "url": "https://linear/COM-42"}
    )

    with (
        patch("code_analysis.get_item", new=AsyncMock(return_value=item)),
        patch("code_analysis.put_item", new=AsyncMock()),
        patch("po.create_story", new=create_story),
    ):
        asyncio.run(accept_suggestion("cs-123"))

    args = create_story.await_args
    assert args is not None
    assert "Planning benefit: cuts triage steps from 10 to 5" in args.args[1]


def test_dismiss_suggestion_marks_dismissed():
    item = {
        "app": "code-suggestions",
        "id": "cs-123",
        "title": "Improve authentication",
        "status": "pending",
    }

    with (
        patch("code_analysis.get_item", new=AsyncMock(return_value=item)),
        patch("code_analysis.put_item", new=AsyncMock()) as put_item,
    ):
        result = asyncio.run(dismiss_suggestion("cs-123"))

    assert result == {"suggestion_id": "cs-123", "status": "dismissed"}
    assert put_item.await_args.kwargs["status"] == "dismissed"


def test_analyze_story_includes_topology_in_prompt():
    with (
        patch(
            "code_analysis.get_article",
            new=AsyncMock(
                side_effect=lambda article_id: (
                    {"content": "TOPO_SENTINEL three-node k3s"}
                    if article_id == "homelab-topology"
                    else {"content": "std"}
                )
            ),
        ),
        patch(
            "code_analysis.issue_client.get_issue",
            new=AsyncMock(
                return_value={"title": "Fix login", "description": "login broken"}
            ),
        ),
        patch(
            "code_analysis.pythia_client.generate_text",
            new=AsyncMock(
                return_value='{"affected_files":[],"risk":"low","effort":"S","notes":"ok"}'
            ),
        ) as mock_gen,
        patch("code_analysis.put_item", new=AsyncMock()),
        patch("code_analysis._append_knowledge", new=AsyncMock()),
    ):
        result = asyncio.run(analyze_story("COM-1", repo_context="a.py"))

    assert "TOPO_SENTINEL" in mock_gen.await_args.args[0]


def test_analyze_story_degrades_when_topology_missing():
    with (
        patch(
            "code_analysis.get_article",
            new=AsyncMock(side_effect=Exception("no wiki")),
        ),
        patch(
            "code_analysis.issue_client.get_issue",
            new=AsyncMock(
                return_value={"title": "Fix login", "description": "login broken"}
            ),
        ),
        patch(
            "code_analysis.pythia_client.generate_text",
            new=AsyncMock(
                return_value='{"affected_files":[],"risk":"low","effort":"S","notes":"ok"}'
            ),
        ) as mock_gen,
        patch("code_analysis.put_item", new=AsyncMock()),
        patch("code_analysis._append_knowledge", new=AsyncMock()),
    ):
        result = asyncio.run(analyze_story("COM-1", repo_context="a.py"))

    assert result["risk"] == "low"
    assert "(topology unavailable)" in mock_gen.await_args.args[0]


class TestAnalyzeLoadsStandards:
    def test_analyze_includes_coding_standards_in_prompt(self):
        with (
            patch(
                "code_analysis.get_article",
                new=AsyncMock(
                    side_effect=lambda article_id: (
                        {"content": "UI MOBILE RULE XYZ"}
                        if article_id == "coding-standards"
                        else {"content": "topo"}
                    )
                ),
            ),
            patch(
                "code_analysis.issue_client.get_issue",
                new=AsyncMock(return_value={"title": "t", "description": "d"}),
            ),
            patch(
                "code_analysis.pythia_client.generate_text",
                new=AsyncMock(
                    return_value='{"affected_files":[],"risk":"low","effort":"S","notes":"","standards":[]}'
                ),
            ) as mock_gen,
            patch("code_analysis.put_item", new=AsyncMock()),
            patch("code_analysis._append_knowledge", new=AsyncMock()),
        ):
            asyncio.run(analyze_story("COM-X", repo_context="a.py"))

        assert "UI MOBILE RULE XYZ" in mock_gen.await_args.args[0]

    def test_analyze_fail_soft_when_standards_missing(self):
        with (
            patch(
                "code_analysis.get_article",
                new=AsyncMock(
                    side_effect=lambda article_id: (
                        _raise("missing")
                        if article_id == "coding-standards"
                        else {"content": "topo"}
                    )
                ),
            ),
            patch(
                "code_analysis.issue_client.get_issue",
                new=AsyncMock(return_value={"title": "t", "description": "d"}),
            ),
            patch(
                "code_analysis.pythia_client.generate_text",
                new=AsyncMock(
                    return_value='{"affected_files":[],"risk":"low","effort":"S","notes":"","standards":[]}'
                ),
            ),
            patch("code_analysis.put_item", new=AsyncMock()),
            patch("code_analysis._append_knowledge", new=AsyncMock()),
        ):
            result = asyncio.run(analyze_story("COM-X", repo_context=""))

        assert isinstance(result, dict)


def _raise(msg):
    raise RuntimeError(msg)


def test_grep_repos_finds_keyword_hits_in_temp_repo():
    with tempfile.TemporaryDirectory() as root:
        repo = os.path.join(root, "micro-army")
        os.makedirs(repo)
        with open(os.path.join(repo, "sample.py"), "w") as f:
            f.write("def handle_login():\n    return 'login'\n")

        hits = _grep_repos(root, ["login"])

    assert hits
    assert any("sample.py" in h for h in hits)


def test_grep_repos_distinguishes_no_matches_from_no_checkout(tmp_path):
    assert _grep_repos(str(tmp_path), ["login"]) is None
    repo = tmp_path / "micro-army"
    repo.mkdir()
    (repo / "sample.py").write_text("def hello(): pass\n")
    assert _grep_repos(str(tmp_path), ["login"]) == []


def test_grep_repos_does_not_treat_failed_search_as_no_matches():
    with tempfile.TemporaryDirectory() as root:
        os.makedirs(os.path.join(root, "micro-army"))
        with patch("code_analysis.subprocess.run", side_effect=OSError("grep failed")):
            assert _grep_repos(root, ["login"]) is None


def test_gather_code_signals_collects_markers_from_temp_repo():
    with tempfile.TemporaryDirectory() as root:
        repo = os.path.join(root, "micro-army")
        os.makedirs(repo)
        with open(os.path.join(repo, "sample.py"), "w") as f:
            f.write("# TODO: fix this\nx = 1\n")

        signals = asyncio.run(_gather_code_signals(root))

    assert "micro-army:" in signals
    assert "sample.py" in signals


def test_gather_code_signals_collects_all_marker_and_suppression_tokens(tmp_path):
    micro_army = tmp_path / "micro-army"
    web = tmp_path / "web"
    micro_army.mkdir()
    web.mkdir()
    samples = {
        micro_army
        / "sample.py": (
            "# TODO one",
            "# FIXME two",
            "# HACK three",
            "# NotImplemented four",
            "value = 1  # noqa: E501",
            "other: int = 1  # type: ignore",
        ),
        web / "sample.ts": ("// @ts-ignore", "// eslint-disable-next-line"),
    }
    for path, source in samples.items():
        path.write_text("\n".join(source) + "\n")

    lines = set(asyncio.run(_gather_code_signals(str(tmp_path))).splitlines())

    assert "micro-army:" in lines
    assert "web:" in lines
    for path, source in samples.items():
        for number, text in enumerate(source, start=1):
            # Grep currently omits -n, so the first field after the path is text.
            excerpt = f"{path}:{text.partition(':')[0]}"
            assert excerpt in lines or f"{path}:{number}" in lines


def test_gather_code_signals_returns_empty_when_no_repo_root():
    assert asyncio.run(_gather_code_signals("")) == ""


def test_parse_review_strips_fences():
    raw = (
        '```json\n{"ui_suggestions":["a"],"technical_suggestions":["b"],'
        '"feasibility":"high","risk":"low","affected_files":["x.py"],'
        '"test_strategy":"t","notes":"n"}\n```'
    )

    result = _parse_review(raw)

    assert result["ui_suggestions"] == ["a"]
    assert result["technical_suggestions"] == ["b"]
    assert result["feasibility"] == "high"
    assert result["risk"] == "low"
    assert result["affected_files"] == ["x.py"]
    assert result["test_strategy"] == "t"
    assert result["notes"] == "n"


def test_parse_review_defaults_on_non_json():
    result = _parse_review("not json")

    assert result["notes"] == "not json"
    assert result["ui_suggestions"] == []
    assert result["feasibility"] == "medium"


def test_review_story_returns_structured_dict():
    generated = (
        '{"ui_suggestions":["u"],"technical_suggestions":["t"],'
        '"feasibility":"high","risk":"low","affected_files":["a.py"],'
        '"test_strategy":"tests","notes":"ok"}'
    )

    with (
        patch(
            "code_analysis._load_review_articles",
            new=AsyncMock(return_value={"coding-standards": "CS"}),
        ),
        patch(
            "code_analysis._grep_repos",
            return_value=["a.py:1"],
        ),
        patch(
            "code_analysis.pythia_client.generate_text",
            new=AsyncMock(return_value=generated),
        ) as mock_gen,
    ):
        result = asyncio.run(
            review_story({"title": "Add dark mode", "description": "toggle"})
        )

    assert set(result) == {
        "affected_files",
        "feasibility",
        "notes",
        "planning_benefit_quantified",
        "planning_benefit_warning",
        "risk",
        "technical_suggestions",
        "test_strategy",
        "ui_suggestions",
        "component_suggestions",
    }
    mock_gen.assert_awaited_once()
    assert "Draft story" in mock_gen.await_args.args[0]
    assert "Add dark mode" in mock_gen.await_args.args[0]


def test_has_quantified_planning_benefit_true_for_measured_claim():
    assert (
        has_quantified_planning_benefit(
            "Planning benefit: cuts triage steps from 10 to 5"
        )
        is True
    )
    assert (
        has_quantified_planning_benefit("Planning benefit: reduces setup time by 20%")
        is True
    )


def test_has_quantified_planning_benefit_false_for_vague_or_missing():
    assert has_quantified_planning_benefit("Planning benefit: faster triage") is False
    assert has_quantified_planning_benefit("no such line here") is False
    assert has_quantified_planning_benefit("") is False


def test_review_story_flags_missing_quantified_planning_benefit():
    generated = (
        '{"ui_suggestions":[],"technical_suggestions":[],'
        '"feasibility":"high","risk":"low","affected_files":[],'
        '"test_strategy":"","notes":""}'
    )

    with (
        patch(
            "code_analysis._load_review_articles",
            new=AsyncMock(return_value={"coding-standards": "CS"}),
        ),
        patch(
            "code_analysis._grep_repos",
            return_value=[],
        ),
        patch(
            "code_analysis.pythia_client.generate_text",
            new=AsyncMock(return_value=generated),
        ),
    ):
        result = asyncio.run(
            review_story({"title": "Improve PM flow", "description": "vague benefit"})
        )

    assert result["planning_benefit_quantified"] is False
    assert "Planning benefit not quantified" in result["planning_benefit_warning"]


def test_review_story_passes_quantified_planning_benefit():
    generated = (
        '{"ui_suggestions":[],"technical_suggestions":[],'
        '"feasibility":"high","risk":"low","affected_files":[],'
        '"test_strategy":"","notes":""}'
    )

    with (
        patch(
            "code_analysis._load_review_articles",
            new=AsyncMock(return_value={"coding-standards": "CS"}),
        ),
        patch(
            "code_analysis._grep_repos",
            return_value=[],
        ),
        patch(
            "code_analysis.pythia_client.generate_text",
            new=AsyncMock(return_value=generated),
        ),
    ):
        result = asyncio.run(
            review_story(
                {
                    "title": "Improve PM flow",
                    "description": "Planning benefit: cuts triage steps from 10 to 5",
                }
            )
        )

    assert result["planning_benefit_quantified"] is True
    assert result["planning_benefit_warning"] == ""
