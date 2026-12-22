import asyncio
import json
from unittest.mock import AsyncMock, Mock

import code_analysis
import pytest
from code_analysis import _grep_repos as real_grep
from profile_code_context import (
    profile_code_context,
    resolve_affected_files,
    story_profile,
)


@pytest.mark.parametrize(
    ("profile", "label", "repos", "app_paths", "standard"),
    [
        (
            " ADMIN ",
            "Admin",
            ("web", "micro-army"),
            ("web/apps/admin/src", "micro-army/services"),
            "WCAG AA",
        ),
        (
            "vimalmenon",
            "Vimal Menon",
            ("web",),
            ("web/apps/vimalmenon/src",),
            "static-export",
        ),
        (
            "completeautomate",
            "Complete Automate",
            ("web",),
            ("web/apps/completeautomate/src",),
            "Jest tests",
        ),
    ],
)
def test_known_profile_context(profile, label, repos, app_paths, standard):
    context = profile_code_context(profile)

    assert context["profile"] == profile.strip().lower()
    assert context["label"] == label
    assert context["repos"] == repos
    assert context["app_paths"] == app_paths
    assert context["primary_repo"] == "web"
    assert any(standard in rule for rule in context["conventions"])


@pytest.mark.parametrize(
    ("profile", "label"),
    [(" Custom ", "custom"), ("default", "default"), (None, "All profiles")],
)
def test_fallback_profile_context(profile, label):
    context = profile_code_context(profile)

    assert context["label"] == label
    assert context["repos"] == ("micro-army", "web")
    assert context["app_paths"] == ("web/apps", "micro-army/services")
    assert context["primary_repo"] is None
    assert "shared repository standards" in context["conventions"][0]
    assert resolve_affected_files(["README.md"], context)["affected_files"] == [
        "README.md"
    ]


def test_story_profile_prefers_title_then_first_nonempty_profile_label():
    labels = ["urgent", "profile: ", " PROFILE: CompleteAutomate ", "profile:admin"]

    assert story_profile(" [vimalmenon] Add page", labels) == "vimalmenon"
    assert story_profile("Add page", labels) == "completeautomate"
    assert story_profile("Add page", ["urgent"]) is None


@pytest.mark.parametrize("profile", ["vimalmenon", "completeautomate"])
def test_resolve_site_paths(profile, tmp_path):
    app_file = f"apps/{profile}/src/page.tsx"
    wrong_repo = "micro-army/services/hestia/src/wrong.py"
    wrong_relative = "./services/hestia/src/wrong.py"
    wrong_absolute = str(tmp_path / wrong_repo)
    outside = str(tmp_path.parent / "outside.py")
    result = resolve_affected_files(
        [
            f"./{app_file}",
            f"/web/{app_file}",
            str(tmp_path / "web" / app_file),
            "package.json",
            wrong_repo,
            wrong_relative,
            wrong_absolute,
            "../outside.py",
            outside,
            wrong_repo,
        ],
        profile_code_context(profile),
        repo_root=str(tmp_path),
    )

    assert result == {
        "affected_files": [f"web/{app_file}", "web/package.json"],
        "violations": [
            wrong_repo,
            wrong_relative,
            wrong_absolute,
            "../outside.py",
            outside,
        ],
        "repo_roots": {"web": str(tmp_path / "web")},
    }


def test_resolve_admin_frontend_and_service_paths():
    result = resolve_affected_files(
        ["apps/admin/src/X.tsx", "services/hestia/src/y.py"],
        profile_code_context("admin"),
    )

    assert result == {
        "affected_files": [
            "web/apps/admin/src/X.tsx",
            "micro-army/services/hestia/src/y.py",
        ],
        "violations": [],
        "repo_roots": {"web": None, "micro-army": None},
    }


def test_resolve_admin_rejects_other_profile_app_paths():
    result = resolve_affected_files(
        ["apps/admin/src/X.tsx", "apps/vimalmenon/src/page.tsx", "apps/completeautomate/src/page.tsx"],
        profile_code_context("admin"),
    )

    assert result["affected_files"] == ["web/apps/admin/src/X.tsx"]
    assert result["violations"] == [
        "apps/vimalmenon/src/page.tsx",
        "apps/completeautomate/src/page.tsx",
    ]


def test_active_context_loads_scope_and_focus(monkeypatch):
    monkeypatch.setattr(
        code_analysis.scope_profiles,
        "get_active_profile_focus",
        AsyncMock(
            return_value={
                "profile": "vimalmenon",
                "label": "Personal site",
                "scope_text": "Portfolio",
                "in_scope": ["Projects", "Writing"],
                "out_of_scope": ["Admin console"],
                "focus": "Organic growth",
                "focus_feature": "SEO",
            }
        ),
    )

    context = asyncio.run(code_analysis._active_code_context())
    prompt = code_analysis.format_profile_context_prompt(context)
    for line in (
        "Active profile: Personal site (vimalmenon)",
        "Repositories: web",
        "Profile scope: Portfolio",
        "In scope: Projects, Writing",
        "Out of scope: Admin console",
        "Current focus: Organic growth",
        "Focus feature: SEO",
    ):
        assert line in prompt


def test_active_context_fails_soft(monkeypatch, caplog):
    monkeypatch.setattr(
        code_analysis.scope_profiles,
        "get_active_profile_focus",
        AsyncMock(side_effect=RuntimeError("focus store unavailable")),
    )

    assert asyncio.run(code_analysis._active_code_context()) is None
    assert "focus store unavailable" in caplog.text


@pytest.fixture
def apollo(monkeypatch, tmp_path):
    mocks = {
        "active": AsyncMock(return_value=profile_code_context("vimalmenon")),
        "issue": AsyncMock(return_value={"title": "Add page"}),
        "generate": AsyncMock(),
        "grep": Mock(return_value=["web/README.md:1"]),
        "store": AsyncMock(),
        "knowledge": AsyncMock(),
        "article": AsyncMock(return_value={"content": "Shared coding standards"}),
    }
    monkeypatch.setattr(code_analysis, "_active_code_context", mocks["active"])
    monkeypatch.setattr(code_analysis.issue_client, "get_issue", mocks["issue"])
    monkeypatch.setattr(code_analysis.pythia_client, "generate_text", mocks["generate"])
    monkeypatch.setattr(code_analysis, "_grep_repos", mocks["grep"])
    monkeypatch.setattr(code_analysis, "put_item", mocks["store"])
    monkeypatch.setattr(code_analysis, "_append_knowledge", mocks["knowledge"])
    monkeypatch.setattr(code_analysis, "get_article", mocks["article"])
    monkeypatch.setattr(code_analysis.settings, "code_analysis_cache_dir", str(tmp_path))
    return mocks


@pytest.mark.parametrize("mode", ["analysis", "analysis_with_evidence", "review"])
def test_apollo_uses_profile_context(mode, apollo, tmp_path):
    page = "apps/vimalmenon/src/app/page.tsx"
    wrong_repo = "micro-army/services/hestia/src/x.py"
    apollo["generate"].return_value = json.dumps(
        {"affected_files": [str(tmp_path / "web" / page), wrong_repo]}
    )
    if mode == "review":
        result = asyncio.run(
            code_analysis.review_story({"title": "[vimalmenon] Add page"})
        )
        assert result["story_profile"] == "vimalmenon"
    else:
        evidence = "supplied code evidence" if mode == "analysis_with_evidence" else None
        result = asyncio.run(code_analysis.analyze_story("COM-1", repo_context=evidence))
        assert result["code_inspected"] is True
        assert result["story_profile"] is None
        assert apollo["store"].await_args.kwargs["analysis"] == result

    prompt = apollo["generate"].await_args.args[0]
    assert "Active profile: Vimal Menon (vimalmenon)" in prompt
    assert "App paths: web/apps/vimalmenon/src" in prompt
    assert "responsive static-export layout" in prompt
    assert "Shared coding standards" in prompt
    if mode == "analysis_with_evidence":
        assert "supplied code evidence" in prompt
        apollo["grep"].assert_not_called()
    else:
        assert "web/README.md:1" in prompt
        assert apollo["grep"].call_args.args[2] == ("web",)
    assert result["profile"] == "vimalmenon"
    assert result["profile_mismatch"] is False
    assert result["affected_files"] == [f"web/{page}"]
    assert result["profile_violations"] == [wrong_repo]


@pytest.mark.parametrize(
    "story",
    [
        {"title": "[vimalmenon] Add page"},
        {"title": "Add page", "labels": ["profile:vimalmenon"]},
    ],
)
def test_apollo_rejects_other_profiles_before_search_or_storage(story, apollo):
    apollo["active"].return_value = profile_code_context("admin")
    apollo["issue"].return_value = story

    analysis = asyncio.run(code_analysis.analyze_story("COM-1", require_storage=True))
    review = asyncio.run(
        code_analysis.review_story(
            {**story, "description": "Planning benefit: cuts 2 steps"}
        )
    )

    for result in (analysis, review):
        assert result["error"] == "profile_mismatch"
        assert result["profile_mismatch"] is True
        assert result["profile"] == "admin"
        assert result["story_profile"] == "vimalmenon"
        assert result["affected_files"] == []
    assert analysis["code_inspected"] is False
    assert review["feasibility"] == "low"
    assert review["planning_benefit_quantified"] is True
    apollo["grep"].assert_not_called()
    for key in ("generate", "store", "knowledge", "article"):
        apollo[key].assert_not_awaited()


def test_apollo_without_active_profile_searches_both_repos(monkeypatch, tmp_path, apollo):
    monkeypatch.setattr(code_analysis, "_grep_repos", real_grep)
    apollo["active"].return_value = None
    apollo["generate"].return_value = '{"affected_files":["sample.py"]}'
    for repo, filename in (("web", "site.ts"), ("micro-army", "sample.py")):
        checkout = tmp_path / repo
        checkout.mkdir()
        (checkout / filename).write_text("page")

    result = asyncio.run(code_analysis.analyze_story("COM-1"))

    assert "profile" not in result
    assert result["affected_files"] == ["sample.py"]
    prompt = apollo["generate"].await_args.args[0]
    assert "Active profile:" not in prompt
    assert "web/site.ts:page" in prompt
    assert "micro-army/sample.py:page" in prompt
