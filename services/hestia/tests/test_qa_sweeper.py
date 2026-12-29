"""Tests for the QA sweeper (COM-72)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import qa_sweeper as sweeper


PLAYWRIGHT_PAYLOAD = {
    "suites": [
        {
            "title": "Admin visual regression tests",
            "file": "tests/admin-visual/admin-pages.spec.ts",
            "specs": [
                {
                    "title": "backlog page matches baseline",
                    "ok": True,
                    "tests": [{"results": [{"status": "passed", "duration": 120}]}],
                }
            ],
            "suites": [
                {
                    "title": "nested suite",
                    "specs": [
                        {
                            "title": "epic detail page matches baseline",
                            "ok": False,
                            "tests": [
                                {
                                    "results": [
                                        {
                                            "status": "failed",
                                            "duration": 50,
                                            "error": {"message": "Screenshot differs from baseline"},
                                        }
                                    ]
                                }
                            ],
                        }
                    ],
                }
            ],
        }
    ],
    "errors": [],
    "stats": {"expected": 1, "unexpected": 1, "skipped": 0},
}

VITEST_PAYLOAD = {
    "success": True,
    "testResults": [
        {
            "name": "/repo/apps/admin/src/pages/EpicDetailPage.test.tsx",
            "status": "passed",
            "assertionResults": [
                {"fullName": "EpicDetailPage renders breadcrumb", "status": "passed", "duration": 12},
                {"fullName": "EpicDetailPage handles loading", "status": "passed", "duration": 9},
            ],
        }
    ],
}


class FakeRunner:
    def __init__(self, returncode=0, stdout="", stderr="", on_run=None):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.on_run = on_run
        self.calls = []

    def __call__(self, command, **kwargs):
        self.calls.append((command, kwargs))
        if self.on_run:
            result = self.on_run(command, kwargs)
            if result is not None:
                return result
        return SimpleNamespace(returncode=self.returncode, stdout=self.stdout, stderr=self.stderr)


class FakeClient:
    def __init__(self, stories=None, qa_api_key=""):
        self.stories = stories or []
        self.qa_api_key = qa_api_key
        self.comments = []
        self.added_comments = []
        self.states = []
        self.qa_passes = []

    def list_in_review_stories(self):
        return self.stories

    def list_comments(self, identifier):
        return self.comments

    def add_comment(self, identifier, body):
        self.added_comments.append((identifier, body))
        return {"id": "c1"}

    def set_state(self, identifier, state):
        self.states.append((identifier, state))
        return {"state": state}

    def submit_qa_pass(self, identifier, **kwargs):
        self.qa_passes.append((identifier, kwargs))
        return {"state": "Done", "verdict": "pass"}


# ---------------------------------------------------------------------------
# Parsers
# ---------------------------------------------------------------------------


def test_parse_playwright_results_flattens_suites_and_failures():
    result = sweeper.parse_playwright_results(json.dumps(PLAYWRIGHT_PAYLOAD))

    assert result.total == 2
    assert result.passed == 1
    assert result.failed == 1
    assert result.skipped == 0
    assert not result.ok
    assert result.tests[0].name == "Admin visual regression tests > backlog page matches baseline"
    assert result.tests[0].status == "passed"
    failed = result.tests[1]
    assert failed.status == "failed"
    assert "Screenshot differs" in failed.error_message
    assert failed.file == "tests/admin-visual/admin-pages.spec.ts"


def test_parse_playwright_results_handles_skipped_and_errors():
    payload = {
        "suites": [
            {
                "specs": [
                    {
                        "title": "skipped test",
                        "tests": [{"results": [{"status": "skipped"}]}],
                    }
                ]
            }
        ],
        "errors": [{"message": "runner warning"}],
    }
    result = sweeper.parse_playwright_results(payload)
    assert result.skipped == 1
    assert not result.ok
    assert result.errors == ["runner warning"]


def test_parse_playwright_results_handles_bad_output_and_stats_fallback():
    bad = sweeper.parse_playwright_results("not json")
    assert bad.parse_error and not bad.ok

    stats_only = sweeper.parse_playwright_results(
        {"suites": [], "stats": {"expected": 3, "unexpected": 1, "skipped": 2}}
    )
    assert stats_only.total == 6
    assert stats_only.passed == 3 and stats_only.failed == 1 and stats_only.skipped == 2
    assert not stats_only.ok


def test_parse_vitest_results():
    result = sweeper.parse_vitest_results(json.dumps(VITEST_PAYLOAD))
    assert result.total == 2
    assert result.passed == 2
    assert result.failed == 0
    assert result.ok
    assert result.tests[0].name == "EpicDetailPage renders breadcrumb"

    failed_payload = {
        "success": False,
        "testResults": [
            {
                "name": "/repo/test.tsx",
                "assertionResults": [
                    {
                        "fullName": "broken test",
                        "status": "failed",
                        "failureMessages": ["Expected one breadcrumb, found two"],
                    }
                ],
            }
        ],
    }
    failed = sweeper.parse_vitest_results(failed_payload)
    assert failed.failed == 1
    assert "found two" in failed.tests[0].error_message
    assert not failed.ok
    assert sweeper.parse_vitest_results("{bad").parse_error


def test_parse_ui_health_results_groups_console_and_duplicate_issues():
    raw = (
        "some noise\n"
        "QA_PROBE_RESULT:"
        + json.dumps(
            {
                "ok": False,
                "issues": [
                    {
                        "route": "/work/epics",
                        "kind": "console-error",
                        "message": "TypeError: x is undefined",
                    },
                    {
                        "route": "/work/epics",
                        "kind": "duplicate-breadcrumb",
                        "message": "Found 2 breadcrumb navigations",
                    },
                    {
                        "route": "/agents/sophia",
                        "kind": "duplicate-header",
                        "message": "Found 2 h1 headers",
                    },
                ],
                "routes": [{"route": "/work/epics"}, {"route": "/agents/sophia"}],
            }
        )
    )
    result = sweeper.parse_ui_health_results(raw)
    assert not result.ok
    assert result.route_count == 2
    assert len(result.console_issues) == 1
    assert len(result.duplicate_issues) == 2
    assert "TypeError" in result.console_issues[0].message

    empty = sweeper.parse_ui_health_results("no marker here")
    assert not empty.ok
    assert empty.parse_error


# ---------------------------------------------------------------------------
# Runners
# ---------------------------------------------------------------------------


def test_run_playwright_tests_invokes_npx_and_parses_stdout(tmp_path):
    (tmp_path / "package.json").write_text("{}")
    payload = dict(PLAYWRIGHT_PAYLOAD)
    payload["suites"][0]["specs"][0]["tests"][0]["results"][0]["status"] = "passed"
    payload["suites"][0]["suites"] = []
    runner = FakeRunner(returncode=0, stdout=json.dumps(payload))

    result = sweeper.run_playwright_tests(web_repo=tmp_path, runner=runner)

    assert result.ok
    assert result.total == 1 and result.passed == 1
    command, kwargs = runner.calls[0]
    assert command[:2] == ["npx", "playwright"]
    assert f"--config={sweeper.DEFAULT_VISUAL_CONFIG}" in command
    assert "--reporter=json" in command
    assert kwargs["cwd"] == str(tmp_path)
    assert "PLAYWRIGHT_JSON_OUTPUT_NAME" in kwargs["env"]


def test_run_playwright_tests_handles_missing_repo_and_failed_runner(tmp_path):
    missing = sweeper.run_playwright_tests(web_repo=tmp_path / "missing")
    assert not missing.ok
    assert "web repo not found" in missing.parse_error

    runner = FakeRunner(returncode=1, stdout="", stderr="npx: command not found")
    result = sweeper.run_playwright_tests(web_repo=tmp_path, runner=runner)
    assert not result.ok
    assert "command not found" in result.parse_error


def test_run_integration_tests_resolves_files_and_parses_vitest(tmp_path):
    pages = tmp_path / "apps" / "admin" / "src" / "pages"
    pages.mkdir(parents=True)
    (pages / "EpicDetailPage.test.tsx").write_text("")
    (pages / "WorkPage.test.tsx").write_text("")
    runner = FakeRunner(returncode=0, stdout=json.dumps(VITEST_PAYLOAD))

    result = sweeper.run_integration_tests(
        web_repo=tmp_path, routes=["/work/epics/COM-90"], runner=runner
    )

    assert result.ok and result.total == 2
    command, kwargs = runner.calls[0]
    assert command[:3] == ["npx", "vitest", "run"]
    assert "src/pages/EpicDetailPage.test.tsx" in command
    assert "--reporter=json" in command
    assert kwargs["cwd"] == str(tmp_path / "apps" / "admin")


def test_run_integration_tests_skips_when_no_mapped_files(tmp_path):
    result = sweeper.run_integration_tests(
        web_repo=tmp_path, routes=["/work/epics/COM-90"], runner=FakeRunner()
    )
    assert result.skipped_no_tests
    assert result.ok


def test_run_ui_health_probe_executes_node_probe(tmp_path):
    (tmp_path / "package.json").write_text("{}")
    payload = json.dumps(
        {
            "ok": True,
            "issues": [],
            "routes": [{"route": "/work/epics", "status": 200, "breadcrumbCount": 1, "h1Count": 1}],
        }
    )
    runner = FakeRunner(returncode=0, stdout="QA_PROBE_RESULT:" + payload)

    result = sweeper.run_ui_health_probe(
        web_repo=tmp_path,
        base_url="http://127.0.0.1:4176",
        routes=["/work/epics", "/work/epics"],
        runner=runner,
    )

    assert result.ok
    assert result.route_count == 1
    command, kwargs = runner.calls[0]
    assert command[0] == "node"
    assert kwargs["cwd"] == str(tmp_path)
    assert kwargs["env"]["QA_BASE_URL"] == "http://127.0.0.1:4176"
    assert json.loads(kwargs["env"]["QA_ROUTES"]) == ["/work/epics"]
    assert kwargs["env"]["PLAYWRIGHT_MODULE_PATH"].endswith("node_modules/playwright")


def test_run_ui_health_probe_missing_repo(tmp_path):
    result = sweeper.run_ui_health_probe(
        web_repo=tmp_path / "missing",
        base_url="http://127.0.0.1:4176",
        routes=["/work/epics"],
    )
    assert not result.ok
    assert "web repo not found" in result.parse_error


# ---------------------------------------------------------------------------
# Routes / mapping / comments
# ---------------------------------------------------------------------------


def test_extract_routes_ignores_urls_and_concretizes_placeholders():
    story = {
        "title": "UX: epic detail",
        "description": "Update `/work/epics/:epicId` and /agents/sophia. See https://github.com/vimalmenon/web/pull/805",
        "labels": ["feature:admin-ui"],
    }
    routes = sweeper.determine_affected_routes(story)
    assert routes == ["/work/epics/COM-90", "/agents/sophia"]


def test_determine_affected_routes_uses_comments_and_fallback():
    story = {"title": "Fix UI", "description": ""}
    comments = [{"body": "Also check /work/llm-config"}]
    assert sweeper.determine_affected_routes(story, comments) == ["/work/llm-config"]
    assert sweeper.determine_affected_routes(story) == list(sweeper.DEFAULT_AFFECTED_ROUTES)


def test_build_failure_reasons_and_comment_include_details():
    result = sweeper.StoryCheckResult(
        identifier="COM-72",
        title="QA sweeper",
        routes=["/work/epics/COM-90"],
        visual=sweeper.PlaywrightRunResult(
            returncode=1,
            total=1,
            passed=0,
            failed=1,
            tests=[
                sweeper.PlaywrightTestResult(
                    name="Admin > epic detail", status="failed", error_message="Screenshot differs"
                )
            ],
        ),
        integration=sweeper.IntegrationRunResult(
            returncode=1,
            total=1,
            passed=0,
            failed=1,
            tests=[
                sweeper.IntegrationTestResult(
                    name="EpicDetailPage breadcrumb", status="failed", error_message="Expected 1 breadcrumb"
                )
            ],
        ),
        ui_health=sweeper.UiHealthResult(
            ok=False,
            issues=[
                sweeper.UiIssue("/work/epics/COM-90", "console-error", "TypeError: undefined"),
                sweeper.UiIssue("/work/epics/COM-90", "duplicate-breadcrumb", "Found 2 breadcrumb navigations"),
            ],
            route_count=1,
        ),
    )
    reasons = sweeper.build_failure_reasons(
        visual=result.visual, integration=result.integration, ui_health=result.ui_health
    )
    result.failure_reasons = reasons
    assert any("Screenshot differs" in reason for reason in reasons) or any(
        "visual test failed" in reason for reason in reasons
    )
    assert any("integration test failed" in reason for reason in reasons)
    assert any("browser console issue" in reason for reason in reasons)
    assert any("UI issue" in reason for reason in reasons)
    comment = sweeper.build_failure_comment(result)
    assert "COM-72" in comment and "In Review" in comment
    assert "Screenshot differs" in comment
    assert "Expected 1 breadcrumb" in comment
    assert "duplicate-breadcrumb" in comment
    assert "/work/epics/COM-90" in comment


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


def test_mnemosyne_client_requests_headers_and_errors():
    calls = []

    def transport(method, url, body, headers):
        calls.append((method, url, body, headers))
        if url.endswith("/api/v1/issues?state=In+Review&limit=200"):
            return 200, {
                "items": [
                    {"identifier": "COM-1", "state": "In Review"},
                    {"identifier": "COM-2", "state": "Done"},
                ]
            }
        if "/comments" in url and method == "GET":
            return 200, {"items": [{"body": "comment"}]}
        if "/qa-review" in url:
            return 200, {"state": "Done", "verdict": "pass"}
        if url.endswith("/state"):
            return 200, {"state": "Done"}
        if "/comments" in url:
            return 200, {"id": "c1"}
        return 404, {"detail": "not found"}

    client = sweeper.MnemosyneClient(
        base_url="http://mnemosyne.test",
        api_key="key",
        qa_api_key="qa-key",
        host_header="mnemosyne.homelab.local",
        transport=transport,
    )

    stories = client.list_in_review_stories()
    assert [story["identifier"] for story in stories] == ["COM-1"]
    assert calls[0][0] == "GET"
    assert calls[0][3]["Host"] == "mnemosyne.homelab.local"
    assert calls[0][3]["X-API-Key"] == "key"

    client.add_comment("COM-1", "failure details")
    assert calls[-1][2] == {"body": "failure details", "author": "qa-sweeper"}

    client.set_state("COM-1", "Done")
    assert calls[-1][2] == {"state": "Done"}

    client.submit_qa_pass("COM-1", submission_token="tok", evidence=["https://ci.example/run/1"])
    qa_call = calls[-1]
    assert qa_call[3]["X-QA-API-Key"] == "qa-key"
    assert qa_call[2]["verdict"] == "pass"
    assert qa_call[2]["submission_token"] == "tok"

    assert client.list_comments("COM-1") == [{"body": "comment"}]

    with pytest.raises(sweeper.MnemosyneAPIError):
        client.request("GET", "/missing")

    no_qa = sweeper.MnemosyneClient(base_url="http://mnemosyne.test", transport=transport)
    with pytest.raises(sweeper.MnemosyneAPIError):
        no_qa.submit_qa_pass("COM-1", submission_token="tok", evidence=["https://ci.example/run/1"])


# ---------------------------------------------------------------------------
# Sweep orchestration
# ---------------------------------------------------------------------------


def _ok_results(monkeypatch):
    monkeypatch.setattr(
        sweeper,
        "run_playwright_tests",
        lambda **kwargs: sweeper.PlaywrightRunResult(
            returncode=0,
            total=1,
            passed=1,
            tests=[sweeper.PlaywrightTestResult(name="visual", status="passed")],
        ),
    )
    monkeypatch.setattr(
        sweeper,
        "run_integration_tests",
        lambda **kwargs: sweeper.IntegrationRunResult(
            returncode=0,
            total=1,
            passed=1,
            tests=[sweeper.IntegrationTestResult(name="integration", status="passed")],
        ),
    )
    monkeypatch.setattr(
        sweeper,
        "run_ui_health_probe",
        lambda **kwargs: sweeper.UiHealthResult(ok=True, route_count=1),
    )


def _fail_results(monkeypatch):
    monkeypatch.setattr(
        sweeper,
        "run_playwright_tests",
        lambda **kwargs: sweeper.PlaywrightRunResult(
            returncode=1,
            total=1,
            passed=0,
            failed=1,
            tests=[
                sweeper.PlaywrightTestResult(
                    name="Admin > epic detail", status="failed", error_message="Screenshot differs"
                )
            ],
        ),
    )
    monkeypatch.setattr(
        sweeper,
        "run_integration_tests",
        lambda **kwargs: sweeper.IntegrationRunResult(
            returncode=0, total=1, passed=1
        ),
    )
    monkeypatch.setattr(
        sweeper,
        "run_ui_health_probe",
        lambda **kwargs: sweeper.UiHealthResult(
            ok=False,
            issues=[
                sweeper.UiIssue("/work/epics/COM-90", "console-error", "TypeError: undefined")
            ],
            route_count=1,
        ),
    )


def test_sweep_story_failure_keeps_in_review_and_posts_comment(monkeypatch):
    _fail_results(monkeypatch)
    client = FakeClient(qa_api_key="qa")
    story = {
        "identifier": "COM-72",
        "title": "Update QA sweeper",
        "description": "Check /work/epics/COM-90",
        "state": "In Review",
    }
    config = sweeper.SweeperConfig(web_repo=Path("/tmp/web"), manage_preview_server=False)

    result = sweeper.sweep_story(client, story, config=config)

    assert not result.passed
    assert not result.marked_done
    assert result.comment_posted is True
    assert client.states == []
    assert client.qa_passes == []
    assert len(client.added_comments) == 1
    identifier, body = client.added_comments[0]
    assert identifier == "COM-72"
    assert "remains in **In Review**" in body
    assert "Screenshot differs" in body
    assert "console-error" in body


def test_sweep_story_pass_submits_qa_pass_with_evidence(monkeypatch):
    _ok_results(monkeypatch)
    client = FakeClient(qa_api_key="qa")
    story = {
        "identifier": "COM-72",
        "title": "Update QA sweeper",
        "description": "Check /work/epics/COM-90",
        "state": "In Review",
        "qa_submission_token": "tok-123",
    }
    config = sweeper.SweeperConfig(
        web_repo=Path("/tmp/web"),
        evidence_urls=["https://github.com/vimalmenon/web/actions/runs/1"],
        manage_preview_server=False,
    )

    result = sweeper.sweep_story(client, story, config=config)

    assert result.passed and result.marked_done
    assert result.comment_posted is False
    assert client.added_comments == []
    assert client.states == []
    assert len(client.qa_passes) == 1
    identifier, kwargs = client.qa_passes[0]
    assert identifier == "COM-72"
    assert kwargs["submission_token"] == "tok-123"
    assert kwargs["evidence"] == ["https://github.com/vimalmenon/web/actions/runs/1"]


def test_sweep_story_pass_without_evidence_sets_state_done(monkeypatch):
    _ok_results(monkeypatch)
    client = FakeClient()
    story = {"identifier": "COM-72", "title": "QA", "state": "In Review"}
    config = sweeper.SweeperConfig(web_repo=Path("/tmp/web"))

    result = sweeper.sweep_story(client, story, config=config)

    assert result.passed and result.marked_done
    assert client.states == [("COM-72", "Done")]


def test_sweep_story_dry_run_makes_no_writes(monkeypatch):
    _ok_results(monkeypatch)
    client = FakeClient()
    story = {"identifier": "COM-72", "title": "QA", "state": "In Review"}
    result = sweeper.sweep_story(
        client, story, config=sweeper.SweeperConfig(web_repo=Path("/tmp/web")), dry_run=True
    )
    assert result.passed and result.dry_run
    assert client.states == [] and client.added_comments == [] and client.qa_passes == []


def test_sweep_story_handles_evaluation_exception(monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("browser crashed")

    monkeypatch.setattr(sweeper, "run_playwright_tests", boom)
    client = FakeClient()
    story = {"identifier": "COM-72", "title": "QA", "state": "In Review"}
    result = sweeper.sweep_story(client, story, config=sweeper.SweeperConfig(web_repo=Path("/tmp/web")))
    assert not result.passed
    assert "browser crashed" in result.error
    assert client.states == []


def test_sweep_story_marking_done_failure_posts_comment(monkeypatch):
    _ok_results(monkeypatch)
    client = FakeClient()
    client.set_state = lambda identifier, state: (_ for _ in ()).throw(RuntimeError("422 Done requires QA pass"))
    story = {"identifier": "COM-72", "title": "QA", "state": "In Review"}
    result = sweeper.sweep_story(client, story, config=sweeper.SweeperConfig(web_repo=Path("/tmp/web")))
    assert not result.passed
    assert "could not mark story Done" in result.failure_reasons[-1]
    assert result.comment_posted
    assert "422 Done requires QA pass" in client.added_comments[0][1]


def test_sweep_in_review_filters_story_ids(monkeypatch):
    _ok_results(monkeypatch)
    client = FakeClient(
        stories=[
            {"identifier": "COM-72", "title": "QA", "state": "In Review"},
            {"identifier": "COM-73", "title": "Other", "state": "In Review"},
        ]
    )
    results = sweeper.sweep_in_review(
        client,
        config=sweeper.SweeperConfig(web_repo=Path("/tmp/web")),
        dry_run=True,
        story_ids=["COM-72"],
    )
    assert [result.identifier for result in results] == ["COM-72"]


def test_cli_main_outputs_json_and_exit_codes(monkeypatch, capsys):
    _ok_results(monkeypatch)
    fake_client = FakeClient(stories=[{"identifier": "COM-72", "title": "QA", "state": "In Review"}])
    monkeypatch.setattr(sweeper, "MnemosyneClient", lambda **kwargs: fake_client)
    # avoid running real checks; monkeypatch sweep_in_review result
    ok_result = sweeper.StoryCheckResult(identifier="COM-72", title="QA", passed=True, routes=["/work/epics"])
    monkeypatch.setattr(sweeper, "sweep_in_review", lambda *a, **k: [ok_result])
    assert sweeper.main(["--json", "--skip-visual", "--skip-integration", "--skip-probe"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["identifier"] == "COM-72" and payload[0]["passed"] is True

    fail_result = sweeper.StoryCheckResult(
        identifier="COM-73", title="QA", passed=False, routes=["/work/epics"], failure_reasons=["visual failed"]
    )
    monkeypatch.setattr(sweeper, "sweep_in_review", lambda *a, **k: [fail_result])
    assert sweeper.main(["--skip-visual", "--skip-integration", "--skip-probe"]) == 1
    out = capsys.readouterr().out
    assert "COM-73: FAIL" in out and "visual failed" in out

    def boom(*args, **kwargs):
        raise RuntimeError("api down")

    monkeypatch.setattr(sweeper, "sweep_in_review", boom)
    assert sweeper.main(["--json", "--skip-visual", "--skip-integration", "--skip-probe"]) == 2
    err = capsys.readouterr().err
    assert "api down" in err
