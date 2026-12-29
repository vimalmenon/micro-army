"""Automated QA sweeper for stories in review (COM-72).

The sweeper no longer marks a story Done just because a PR merged.  For every
story in ``In Review`` it runs:

1. Playwright visual regression tests (JSON reporter output is parsed)
2. Affected-page integration tests (Vitest JSON output is parsed)
3. A browser health probe that visits the affected admin routes and checks
   for console errors/warnings and duplicate UI elements (breadcrumbs/headers)
4. Only marks the story Done (via QA pass when evidence is configured, else
   direct state transition) when every check passes

On any failure the story stays ``In Review`` and a comment explaining the
failure is added to the issue.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

DEFAULT_VISUAL_CONFIG = "playwright.admin-visual.config.ts"
DEFAULT_BASE_URL = "http://127.0.0.1:4176"
DEFAULT_MNEMOSYNE_URL = "http://192.168.10.200"
DEFAULT_HOST_HEADER = "mnemosyne.homelab.local"
DEFAULT_REVIEWER = "qa-sweeper"

# Sample admin routes used when a story does not mention concrete routes.
DEFAULT_AFFECTED_ROUTES: tuple[str, ...] = (
    "/stories/backlog",
    "/work/stories/epics",
    "/work/epics/COM-90",
    "/work/stories/epics/COM-101",
    "/agents/sophia",
)

# Map routes to existing Vitest page/integration test files in the web repo.
ROUTE_TEST_FILES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("/work/epics/", ("src/pages/EpicDetailPage.test.tsx", "src/pages/WorkStoryDetailPage.test.tsx")),
    ("/work/epics", ("src/pages/WorkPage.test.tsx", "src/pages/EpicDetailPage.test.tsx")),
    ("/work/stories/epics/", ("src/pages/StoryDetailPage.test.tsx",)),
    ("/work/stories/improvements/", ("src/pages/ImprovementDetailPage.test.tsx",)),
    ("/work/stories", ("src/pages/WorkStoriesPage.test.tsx", "src/pages/WorkPage.test.tsx")),
    ("/work/improvements", ("src/pages/ImprovementsListPage.test.tsx",)),
    ("/work/messages/", ("src/pages/MessageDetailPage.test.tsx",)),
    ("/work/messages", ("src/pages/MessageDetailPage.test.tsx", "src/pages/MessagesPage.test.tsx")),
    ("/work/llm-config", ("src/pages/LLMConfigPage.test.tsx",)),
    ("/agents/", ("src/pages/AgentDetail.test.tsx",)),
    ("/agents", ("src/pages/Agents.test.tsx", "src/pages/AgentDetail.test.tsx")),
    ("/leads/", ("src/pages/LeadDetailPage.test.tsx",)),
    ("/leads", ("src/pages/LeadsPage.test.tsx", "src/pages/LeadDetailPage.test.tsx")),
    ("/stories/backlog", ("src/pages/BacklogPage.test.tsx",)),
    ("/stories", ("src/pages/BacklogPage.test.tsx",)),
)

# Route literals in story text/comments. Avoid matching paths inside URLs.
ROUTE_RE = re.compile(
    r"(?<![A-Za-z0-9_.:/-])"
    r"(/(?:work|stories|agents|leads|team|features|wiki|knowledge-hub|analytics|"
    r"infrastructure|notifications|about|system|sophia-qa|llm-config)"
    r"(?:/[A-Za-z0-9_\-.:${}]+)*)"
)

DEFAULT_ROUTE_SAMPLES: dict[str, str] = {
    ":epicId": "COM-90",
    ":storyId": "COM-101",
    ":id": "sophia",
    ":identifier": "COM-101",
    ":leadId": "lead-1",
    ":messageId": "m1",
}


class SweeperError(RuntimeError):
    """Base error raised by the QA sweeper."""


class MnemosyneAPIError(SweeperError):
    """Raised when a Mnemosyne API request fails."""


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


@dataclass
class PlaywrightTestResult:
    name: str
    status: str
    duration_ms: int = 0
    error_message: str = ""
    file: str = ""


@dataclass
class PlaywrightRunResult:
    command: list[str] = field(default_factory=list)
    returncode: int = 0
    total: int = 0
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    tests: list[PlaywrightTestResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    parse_error: str = ""
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return (
            self.returncode == 0
            and self.failed == 0
            and self.passed > 0
            and not self.parse_error
            and not self.errors
        )


@dataclass
class IntegrationTestResult:
    name: str
    status: str
    duration_ms: int = 0
    error_message: str = ""
    file: str = ""


@dataclass
class IntegrationRunResult:
    command: list[str] = field(default_factory=list)
    returncode: int = 0
    total: int = 0
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    tests: list[IntegrationTestResult] = field(default_factory=list)
    parse_error: str = ""
    skipped_no_tests: bool = False
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        if self.skipped_no_tests:
            return True
        return (
            self.returncode == 0
            and self.failed == 0
            and self.passed > 0
            and not self.parse_error
        )


@dataclass
class UiIssue:
    route: str
    kind: str
    message: str


@dataclass
class UiHealthResult:
    ok: bool
    issues: list[UiIssue] = field(default_factory=list)
    route_count: int = 0
    parse_error: str = ""
    stdout: str = ""

    @property
    def console_issues(self) -> list[UiIssue]:
        return [
            issue
            for issue in self.issues
            if issue.kind in {"console-error", "console-warning", "page-error"}
        ]

    @property
    def duplicate_issues(self) -> list[UiIssue]:
        return [
            issue
            for issue in self.issues
            if issue.kind.startswith("duplicate-") or issue.kind in {"page-http-error", "page-load-error"}
        ]


@dataclass
class StoryCheckResult:
    identifier: str
    title: str
    routes: list[str]
    visual: PlaywrightRunResult | None = None
    integration: IntegrationRunResult | None = None
    ui_health: UiHealthResult | None = None
    passed: bool = False
    failure_reasons: list[str] = field(default_factory=list)
    comment_posted: bool = False
    marked_done: bool = False
    dry_run: bool = False
    error: str = ""


@dataclass
class SweeperConfig:
    web_repo: Path = field(default_factory=lambda: Path(os.getenv("QA_SWEEPER_WEB_REPO", "~/code/vimalmenon.com/web")).expanduser())
    visual_config: str = DEFAULT_VISUAL_CONFIG
    base_url: str = field(default_factory=lambda: os.getenv("QA_SWEEPER_BASE_URL", DEFAULT_BASE_URL))
    timeout_seconds: int = 600
    probe_timeout_seconds: int = 120
    visual_enabled: bool = True
    integration_enabled: bool = True
    probe_enabled: bool = True
    manage_preview_server: bool = False
    evidence_urls: list[str] = field(default_factory=list)
    reviewer: str = DEFAULT_REVIEWER
    admin_dir: str = "apps/admin"


# ---------------------------------------------------------------------------
# Mnemosyne client
# ---------------------------------------------------------------------------


Transport = Callable[[str, str, Any, dict[str, str]], tuple[int, Any]]


class MnemosyneClient:
    """Small synchronous client for the Mnemosyne issue API."""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_MNEMOSYNE_URL,
        api_key: str = "",
        qa_api_key: str = "",
        host_header: str = DEFAULT_HOST_HEADER,
        timeout: float = 20.0,
        transport: Transport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.qa_api_key = qa_api_key
        self.host_header = host_header
        self.timeout = timeout
        self._transport = transport

    def _default_transport(
        self, method: str, url: str, body: Any, headers: dict[str, str]
    ) -> tuple[int, Any]:
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                payload = raw
            return exc.code, payload
        except urllib.error.URLError as exc:
            raise MnemosyneAPIError(f"Mnemosyne request failed: {exc}") from exc

    def request(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        query: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        expected: tuple[int, ...] = (200, 201),
    ) -> Any:
        url = f"{self.base_url}{path}"
        if query:
            url = f"{url}?{urllib.parse.urlencode(query)}"
        headers = {
            "Host": self.host_header,
            "X-API-Key": self.api_key,
            "Content-Type": "application/json",
            "X-Actor": DEFAULT_REVIEWER,
        }
        if extra_headers:
            headers.update(extra_headers)
        transport = self._transport or self._default_transport
        status, payload = transport(method, url, body, headers)
        if status not in expected:
            detail = payload.get("detail") if isinstance(payload, dict) else payload
            raise MnemosyneAPIError(f"{method} {path} failed ({status}): {detail}")
        return payload

    def list_in_review_stories(self, limit: int = 200) -> list[dict[str, Any]]:
        payload = self.request(
            "GET", "/api/v1/issues", query={"state": "In Review", "limit": limit}
        )
        items = payload.get("items", []) if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            raise MnemosyneAPIError("invalid issues list response")
        return [item for item in items if isinstance(item, dict) and item.get("state") == "In Review"]

    def list_comments(self, identifier: str) -> list[dict[str, Any]]:
        payload = self.request("GET", f"/api/v1/issues/{identifier}/comments")
        items = payload.get("items", []) if isinstance(payload, dict) else payload
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []

    def add_comment(self, identifier: str, body: str) -> Any:
        return self.request(
            "POST",
            f"/api/v1/issues/{identifier}/comments",
            body={"body": body, "author": "qa-sweeper"},
        )

    def set_state(self, identifier: str, state: str) -> Any:
        return self.request(
            "POST", f"/api/v1/issues/{identifier}/state", body={"state": state}
        )

    def submit_qa_pass(
        self,
        identifier: str,
        *,
        submission_token: str,
        evidence: Sequence[str],
        findings: str = "Automated QA sweeper: visual, integration and browser checks passed.",
        reviewer: str = DEFAULT_REVIEWER,
    ) -> Any:
        if not self.qa_api_key:
            raise MnemosyneAPIError("MNEMOSYNE_QA_API_KEY is required to submit a QA pass")
        return self.request(
            "POST",
            f"/api/v1/issues/{identifier}/qa-review",
            body={
                "verdict": "pass",
                "submission_token": submission_token,
                "evidence": list(evidence),
                "findings": findings,
                "reviewer": reviewer,
            },
            extra_headers={"X-QA-API-Key": self.qa_api_key},
        )


# ---------------------------------------------------------------------------
# Affected routes and integration test mapping
# ---------------------------------------------------------------------------


def extract_routes(text: str) -> list[str]:
    """Extract admin route literals from free text, deduped in order."""
    routes: list[str] = []
    for match in ROUTE_RE.finditer(text or ""):
        route = match.group(1).rstrip(".,;:)'\"")
        if not route or route in routes:
            continue
        # Ignore partial prefixes that are just top-level groups without a
        # second segment when a longer concrete route exists later? Keep them;
        # callers can still map them.
        routes.append(route)
    return routes


def _concretize_route(route: str) -> str:
    result = route
    for placeholder, sample in DEFAULT_ROUTE_SAMPLES.items():
        result = result.replace(placeholder, sample)
    return result


def determine_affected_routes(
    story: dict[str, Any], comments: Sequence[dict[str, Any]] | None = None
) -> list[str]:
    """Determine concrete admin routes affected by a story."""
    parts: list[str] = [
        str(story.get("title") or ""),
        str(story.get("description") or ""),
        str(story.get("acceptance_criteria") or ""),
        " ".join(str(label) for label in (story.get("labels") or [])),
    ]
    for comment in comments or []:
        parts.append(str(comment.get("body") or ""))
    routes = extract_routes("\n".join(parts))
    concrete: list[str] = []
    for route in routes:
        route = _concretize_route(route)
        normalized = route if route.startswith("/") else f"/{route}"
        if normalized not in concrete:
            concrete.append(normalized)
    # Prefer concrete routes over bare group prefixes when both are present.
    return concrete or list(DEFAULT_AFFECTED_ROUTES)


def resolve_integration_test_files(web_repo: Path, routes: Iterable[str]) -> list[str]:
    """Resolve existing Vitest test files for the affected admin routes."""
    admin_dir = Path(web_repo) / "apps" / "admin"
    files: list[str] = []
    for route in routes:
        matches: list[str] = []
        for prefix, candidates in ROUTE_TEST_FILES:
            if route == prefix or route.startswith(prefix):
                matches = list(candidates)
                break
        if not matches:
            continue
        for candidate in matches:
            if candidate in files:
                continue
            if (admin_dir / candidate).exists():
                files.append(candidate)
    return files


# ---------------------------------------------------------------------------
# Parsing test results
# ---------------------------------------------------------------------------


def _extract_json(raw: str) -> Any:
    text = (raw or "").strip()
    if not text:
        raise ValueError("empty command output")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start : end + 1])
        raise


def _flatten_playwright_suites(
    suites: Sequence[dict[str, Any]], parents: Sequence[str] = (), inherited_file: str = ""
) -> list[tuple[dict[str, Any], str, str]]:
    results: list[tuple[dict[str, Any], str, str]] = []
    for suite in suites:
        if not isinstance(suite, dict):
            continue
        title = str(suite.get("title") or "")
        path_parts = [p for p in (*parents, title) if p]
        file = str(suite.get("file") or inherited_file or "")
        for spec in suite.get("specs") or []:
            if isinstance(spec, dict):
                results.append((spec, file, " > ".join(path_parts)))
        nested = suite.get("suites") or []
        if nested:
            results.extend(_flatten_playwright_suites(nested, tuple(path_parts), file))
    return results


def parse_playwright_results(
    raw: str | bytes | dict[str, Any],
) -> PlaywrightRunResult:
    """Parse Playwright's JSON reporter payload into a structured result."""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    try:
        payload = raw if isinstance(raw, dict) else _extract_json(raw)
    except (ValueError, json.JSONDecodeError) as exc:
        return PlaywrightRunResult(parse_error=f"could not parse Playwright JSON output: {exc}")

    if not isinstance(payload, dict):
        return PlaywrightRunResult(parse_error="Playwright JSON output is not an object")

    tests: list[PlaywrightTestResult] = []
    errors: list[str] = []
    for error in payload.get("errors") or []:
        if isinstance(error, dict):
            errors.append(str(error.get("message") or error.get("stack") or error))
        elif error:
            errors.append(str(error))

    for spec, file, suite_title in _flatten_playwright_suites(payload.get("suites") or []):
        spec_tests = spec.get("tests") or []
        if not spec_tests:
            continue
        for test in spec_tests:
            if not isinstance(test, dict):
                continue
            results = test.get("results") or []
            last = results[-1] if results else {}
            status = str(last.get("status") or ("passed" if spec.get("ok") else "failed"))
            if status == "expected" or status == "passed":
                normalized = "passed"
            elif status in {"skipped", "pending"}:
                normalized = "skipped"
            elif status in {"timedOut", "timedout"}:
                normalized = "timedOut"
            elif status in {"interrupted"}:
                normalized = "interrupted"
            else:
                normalized = "failed"
            error_message = ""
            error_obj = last.get("error") or {}
            if isinstance(error_obj, dict):
                error_message = str(error_obj.get("message") or error_obj.get("stack") or "")
            elif error_obj:
                error_message = str(error_obj)
            if not error_message and results:
                errors_list = last.get("errors") or []
                if errors_list and isinstance(errors_list[0], dict):
                    error_message = str(errors_list[0].get("message") or "")
            title = str(spec.get("title") or "")
            name = f"{suite_title} > {title}".strip(" >") if suite_title else title
            duration = int(last.get("duration") or 0)
            tests.append(
                PlaywrightTestResult(
                    name=name,
                    status=normalized,
                    duration_ms=duration,
                    error_message=error_message.strip(),
                    file=file,
                )
            )

    if not tests and payload.get("stats"):
        stats = payload.get("stats") or {}
        return PlaywrightRunResult(
            total=int(stats.get("expected") or 0) + int(stats.get("unexpected") or 0) + int(stats.get("skipped") or 0),
            passed=int(stats.get("expected") or 0),
            failed=int(stats.get("unexpected") or 0),
            skipped=int(stats.get("skipped") or 0),
            errors=errors,
        )

    passed = sum(1 for test in tests if test.status == "passed")
    failed = sum(1 for test in tests if test.status in {"failed", "timedOut", "interrupted"})
    skipped = sum(1 for test in tests if test.status == "skipped")
    return PlaywrightRunResult(
        total=len(tests),
        passed=passed,
        failed=failed,
        skipped=skipped,
        tests=tests,
        errors=errors,
    )


def parse_vitest_results(raw: str | bytes | dict[str, Any]) -> IntegrationRunResult:
    """Parse Vitest JSON reporter output into a structured result."""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    try:
        payload = raw if isinstance(raw, dict) else _extract_json(raw)
    except (ValueError, json.JSONDecodeError) as exc:
        return IntegrationRunResult(parse_error=f"could not parse Vitest JSON output: {exc}")
    if not isinstance(payload, dict):
        return IntegrationRunResult(parse_error="Vitest JSON output is not an object")

    tests: list[IntegrationTestResult] = []
    for file_result in payload.get("testResults") or []:
        if not isinstance(file_result, dict):
            continue
        file_name = str(file_result.get("name") or "")
        for assertion in file_result.get("assertionResults") or []:
            if not isinstance(assertion, dict):
                continue
            status_raw = str(assertion.get("status") or "")
            if status_raw == "passed":
                status = "passed"
            elif status_raw in {"pending", "skipped", "todo"}:
                status = "skipped"
            else:
                status = "failed"
            failure_messages = assertion.get("failureMessages") or []
            tests.append(
                IntegrationTestResult(
                    name=str(assertion.get("fullName") or assertion.get("title") or file_name),
                    status=status,
                    duration_ms=int(assertion.get("duration") or 0),
                    error_message="\n".join(str(m) for m in failure_messages).strip(),
                    file=file_name,
                )
            )

    passed = sum(1 for test in tests if test.status == "passed")
    failed = sum(1 for test in tests if test.status == "failed")
    skipped = sum(1 for test in tests if test.status == "skipped")
    parse_error = ""
    if not tests and payload.get("success") is False and not payload.get("testResults"):
        parse_error = "Vitest reported failure without test results"
    return IntegrationRunResult(
        total=len(tests),
        passed=passed,
        failed=failed,
        skipped=skipped,
        tests=tests,
        parse_error=parse_error,
    )


# ---------------------------------------------------------------------------
# Subprocess runners
# ---------------------------------------------------------------------------

Runner = Callable[..., Any]


def _run_command(
    command: list[str],
    *,
    cwd: Path,
    env: dict[str, str] | None,
    timeout: int,
    runner: Runner,
) -> tuple[int, str, str]:
    try:
        completed = runner(
            command,
            cwd=str(cwd),
            env=env,
            timeout=timeout,
            capture_output=True,
            text=True,
        )
        return (
            int(getattr(completed, "returncode", 1)),
            str(getattr(completed, "stdout", "") or ""),
            str(getattr(completed, "stderr", "") or ""),
        )
    except subprocess.TimeoutExpired:
        return 124, "", f"command timed out after {timeout}s"
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except OSError as exc:
        return 1, "", str(exc)


def run_playwright_tests(
    *,
    web_repo: Path | str,
    config: str = DEFAULT_VISUAL_CONFIG,
    timeout: int = 600,
    runner: Runner | None = None,
    extra_args: Sequence[str] = (),
    env: dict[str, str] | None = None,
) -> PlaywrightRunResult:
    """Run Playwright visual regression tests and parse JSON results."""
    repo = Path(web_repo).expanduser()
    command = [
        "npx",
        "playwright",
        "test",
        f"--config={config}",
        "--reporter=json",
        *extra_args,
    ]
    if not repo.exists():
        return PlaywrightRunResult(
            command=command,
            returncode=127,
            parse_error=f"web repo not found: {repo}",
        )
    output_fd, output_name = tempfile.mkstemp(prefix="qa-sweeper-playwright-", suffix=".json")
    os.close(output_fd)
    run_env = os.environ.copy()
    run_env.update(env or {})
    run_env["PLAYWRIGHT_JSON_OUTPUT_NAME"] = output_name
    try:
        returncode, stdout, stderr = _run_command(
            command,
            cwd=repo,
            env=run_env,
            timeout=timeout,
            runner=runner or subprocess.run,
        )
        output_path = Path(output_name)
        if output_path.exists() and output_path.stat().st_size > 0:
            file_output = output_path.read_text(encoding="utf-8")
            if file_output.strip():
                stdout = file_output
    finally:
        try:
            os.unlink(output_name)
        except OSError:
            pass
    result = parse_playwright_results(stdout or stderr)
    result.command = command
    result.returncode = returncode
    result.stdout = stdout
    result.stderr = stderr
    if result.parse_error and stderr.strip():
        result.parse_error = f"{result.parse_error}: {stderr.strip()[:500]}"
    if returncode != 0 and not result.parse_error and result.failed == 0 and not result.tests and not result.errors:
        result.parse_error = (stderr or stdout or f"Playwright exited {returncode}").strip()[:1000]
    return result


def run_integration_tests(
    *,
    web_repo: Path | str,
    routes: Iterable[str],
    timeout: int = 300,
    runner: Runner | None = None,
    extra_files: Sequence[str] = (),
    env: dict[str, str] | None = None,
) -> IntegrationRunResult:
    """Run Vitest page/integration tests for the affected routes."""
    repo = Path(web_repo).expanduser()
    test_files = resolve_integration_test_files(repo, routes)
    for extra in extra_files:
        if extra not in test_files:
            test_files.append(extra)
    if not test_files:
        return IntegrationRunResult(skipped_no_tests=True)

    admin_dir = repo / "apps" / "admin"
    command = [
        "npx",
        "vitest",
        "run",
        *test_files,
        "--reporter=json",
    ]
    if not admin_dir.exists():
        return IntegrationRunResult(
            command=command,
            returncode=127,
            parse_error=f"admin app directory not found: {admin_dir}",
        )
    returncode, stdout, stderr = _run_command(
        command,
        cwd=admin_dir,
        env={**os.environ, **(env or {})},
        timeout=timeout,
        runner=runner or subprocess.run,
    )
    result = parse_vitest_results(stdout or stderr)
    result.command = command
    result.returncode = returncode
    result.stdout = stdout
    result.stderr = stderr
    if returncode != 0 and not result.parse_error and result.failed == 0 and not result.tests:
        result.parse_error = (stderr or stdout or f"Vitest exited {returncode}").strip()[:1000]
    return result


# Playwright browser probe script, executed with Node from the web repo.
UI_HEALTH_PROBE_SCRIPT = r"""
const { chromium } = require(process.env.PLAYWRIGHT_MODULE_PATH || 'playwright');
(async () => {
  const baseUrl = process.env.QA_BASE_URL || 'http://127.0.0.1:4176';
  const routes = JSON.parse(process.env.QA_ROUTES || '[]');
  const browser = await chromium.launch({ headless: true });
  const issues = [];
  const routeResults = [];
  try {
    for (const route of routes) {
      const context = await browser.newContext({
        viewport: { width: 1440, height: 1000 },
        colorScheme: 'light',
        locale: 'en-US',
        reducedMotion: 'reduce',
      });
      const page = await context.newPage();
      const messages = [];
      page.on('console', (msg) => {
        const type = msg.type();
        if (type === 'error' || type === 'warning') {
          messages.push({ level: type, text: msg.text() });
        }
      });
      page.on('pageerror', (err) => messages.push({ level: 'pageerror', text: err.message }));
      let status = 0;
      try {
        const response = await page.goto(baseUrl + route, {
          waitUntil: 'networkidle',
          timeout: 30000,
        });
        status = response ? response.status() : 0;
        await page.waitForTimeout(400);
      } catch (err) {
        issues.push({ route, kind: 'page-load-error', message: String(err && err.message ? err.message : err) });
        await context.close();
        continue;
      }
      if (status >= 400) {
        issues.push({ route, kind: 'page-http-error', message: `HTTP ${status} for ${route}` });
      }
      const breadcrumbCount = await page.locator('nav[aria-label="Breadcrumb"]').count();
      const h1Count = await page.locator('h1').count();
      if (breadcrumbCount > 1) {
        issues.push({ route, kind: 'duplicate-breadcrumb', message: `Found ${breadcrumbCount} breadcrumb navigations on ${route}` });
      }
      if (h1Count > 1) {
        issues.push({ route, kind: 'duplicate-header', message: `Found ${h1Count} h1 headers on ${route}` });
      }
      for (const item of messages) {
        const kind = item.level === 'warning' ? 'console-warning' : item.level === 'pageerror' ? 'page-error' : 'console-error';
        issues.push({ route, kind, message: item.text });
      }
      routeResults.push({ route, status, breadcrumbCount, h1Count, messages });
      await context.close();
    }
  } finally {
    await browser.close();
  }
  console.log('QA_PROBE_RESULT:' + JSON.stringify({ ok: issues.length === 0, issues, routes: routeResults }));
})().catch((err) => {
  console.log('QA_PROBE_RESULT:' + JSON.stringify({
    ok: false,
    issues: [{ route: '', kind: 'probe-error', message: String(err && err.stack ? err.stack : err) }],
    routes: [],
  }));
  process.exitCode = 1;
});
"""


def parse_ui_health_results(raw: str | bytes) -> UiHealthResult:
    """Parse the browser probe output into structured issues."""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    text = raw or ""
    marker = "QA_PROBE_RESULT:"
    payload_text = ""
    if marker in text:
        payload_text = text.split(marker, 1)[1].strip().splitlines()[0]
    else:
        stripped = text.strip()
        if stripped.startswith("{"):
            payload_text = stripped
        else:
            for line in reversed(stripped.splitlines()):
                if line.strip().startswith("{"):
                    payload_text = line.strip()
                    break
    if not payload_text:
        return UiHealthResult(ok=False, parse_error="probe produced no JSON result", stdout=text)
    try:
        payload = json.loads(payload_text)
    except json.JSONDecodeError as exc:
        return UiHealthResult(ok=False, parse_error=f"could not parse probe JSON: {exc}", stdout=text)
    issues: list[UiIssue] = []
    for item in payload.get("issues") or []:
        if not isinstance(item, dict):
            continue
        issues.append(
            UiIssue(
                route=str(item.get("route") or ""),
                kind=str(item.get("kind") or "unknown"),
                message=str(item.get("message") or ""),
            )
        )
    routes = payload.get("routes") or []
    return UiHealthResult(
        ok=bool(payload.get("ok")) and not issues,
        issues=issues,
        route_count=len(routes) if isinstance(routes, list) else 0,
        stdout=text,
    )


def run_ui_health_probe(
    *,
    web_repo: Path | str,
    base_url: str,
    routes: Sequence[str],
    timeout: int = 120,
    runner: Runner | None = None,
    env: dict[str, str] | None = None,
) -> UiHealthResult:
    """Visit affected routes in Chromium and check console/duplicate UI issues."""
    repo = Path(web_repo).expanduser()
    if not repo.exists():
        return UiHealthResult(ok=False, parse_error=f"web repo not found: {repo}")
    unique_routes: list[str] = []
    for route in routes:
        if route not in unique_routes:
            unique_routes.append(route)
    with tempfile.TemporaryDirectory(prefix="qa-sweeper-probe-") as tmp:
        script_path = Path(tmp) / "probe.cjs"
        script_path.write_text(UI_HEALTH_PROBE_SCRIPT, encoding="utf-8")
        run_env = os.environ.copy()
        run_env.update(env or {})
        run_env["QA_BASE_URL"] = base_url
        run_env["QA_ROUTES"] = json.dumps(unique_routes)
        run_env["PLAYWRIGHT_MODULE_PATH"] = str(repo / "node_modules" / "playwright")
        returncode, stdout, stderr = _run_command(
            ["node", str(script_path)],
            cwd=repo,
            env=run_env,
            timeout=timeout,
            runner=runner or subprocess.run,
        )
    result = parse_ui_health_results(stdout or stderr)
    if returncode != 0 and result.ok:
        result.ok = False
        result.parse_error = (stderr or stdout or f"probe exited {returncode}").strip()[:500]
    result.route_count = result.route_count or len(unique_routes)
    return result


@contextmanager
def _preview_server(web_repo: Path, base_url: str, timeout: int = 60):
    """Optionally start the admin mock preview server for the browser probe."""
    parsed = urllib.parse.urlparse(base_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 4176
    try:
        with socket.create_connection((host, port), timeout=1):
            yield
            return
    except OSError:
        pass
    command = [
        "npm",
        "run",
        "preview",
        "-w",
        "@repo/admin",
        "--",
        "--host",
        host,
        "--port",
        str(port),
        "--strictPort",
    ]
    process = subprocess.Popen(
        command,
        cwd=str(web_repo),
        env={**os.environ, "VITE_USE_MOCK_API": "true"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                with socket.create_connection((host, port), timeout=1):
                    break
            except OSError:
                if process.poll() is not None:
                    raise SweeperError("admin preview server exited before becoming ready")
                time.sleep(0.5)
        else:
            raise SweeperError(f"admin preview server did not start within {timeout}s")
        yield
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


# ---------------------------------------------------------------------------
# Failure reporting and story sweep
# ---------------------------------------------------------------------------


def _first_line(text: str, limit: int = 300) -> str:
    cleaned = " ".join((text or "").split())
    if len(cleaned) > limit:
        return cleaned[: limit - 1] + "…"
    return cleaned


def build_failure_reasons(
    *,
    visual: PlaywrightRunResult | None,
    integration: IntegrationRunResult | None,
    ui_health: UiHealthResult | None,
) -> list[str]:
    reasons: list[str] = []
    if visual is not None and not visual.ok:
        if visual.parse_error:
            reasons.append(f"visual regression runner: {_first_line(visual.parse_error)}")
        for test in visual.tests:
            if test.status in {"failed", "timedOut", "interrupted"}:
                reasons.append(f"visual test failed: {test.name}")
        for error in visual.errors:
            reasons.append(f"visual runner error: {_first_line(error)}")
        if visual.failed == 0 and visual.passed == 0 and visual.total == 0 and not visual.parse_error:
            reasons.append("visual regression ran no tests")
        if visual.returncode != 0 and not reasons:
            reasons.append(f"Playwright exited {visual.returncode}")
    if integration is not None and not integration.ok:
        if integration.parse_error:
            reasons.append(f"integration runner: {_first_line(integration.parse_error)}")
        for test in integration.tests:
            if test.status == "failed":
                reasons.append(f"integration test failed: {test.name}")
        if integration.failed == 0 and integration.passed == 0 and not integration.parse_error:
            reasons.append("integration tests ran no passing tests")
        if integration.returncode != 0 and not reasons:
            reasons.append(f"Vitest exited {integration.returncode}")
    if ui_health is not None and not ui_health.ok:
        if ui_health.parse_error:
            reasons.append(f"browser probe: {_first_line(ui_health.parse_error)}")
        for issue in ui_health.console_issues:
            reasons.append(f"browser console issue on {issue.route}: {_first_line(issue.message)}")
        for issue in ui_health.duplicate_issues:
            reasons.append(f"UI issue on {issue.route}: {_first_line(issue.message)}")
        if not ui_health.issues and not ui_health.parse_error:
            reasons.append("browser probe failed without details")
    return reasons


def build_failure_comment(result: StoryCheckResult) -> str:
    lines: list[str] = [
        "## QA sweeper: automated UI verification failed",
        "",
        f"Story **{result.identifier}** remains in **In Review** because the automated UI checks did not pass.",
        "",
        f"Affected routes: {', '.join(f'`{route}`' for route in result.routes) if result.routes else '(none detected)'}",
        "",
    ]
    if result.visual is not None:
        lines.append("### Visual regression tests (Playwright)")
        visual = result.visual
        if visual.ok:
            lines.append(f"Passed ({visual.passed} tests).")
        else:
            if visual.parse_error:
                lines.append(f"- Runner error: {_first_line(visual.parse_error)}")
            failed_tests = [t for t in visual.tests if t.status in {"failed", "timedOut", "interrupted"}]
            for test in failed_tests:
                detail = _first_line(test.error_message, 500) or "test failed"
                lines.append(f"- FAILED `{test.name}`: {detail}")
            for error in visual.errors[:3]:
                lines.append(f"- Runner error: {_first_line(error)}")
            if not failed_tests and not visual.parse_error:
                lines.append(f"- Playwright exited with code {visual.returncode}; no passing tests were parsed.")
        lines.append("")
    if result.integration is not None:
        lines.append("### Integration tests for affected pages")
        integration = result.integration
        if integration.skipped_no_tests:
            lines.append("No mapped integration test files were found for the affected routes.")
        elif integration.ok:
            lines.append(f"Passed ({integration.passed} tests).")
        else:
            if integration.parse_error:
                lines.append(f"- Runner error: {_first_line(integration.parse_error)}")
            for test in integration.tests:
                if test.status == "failed":
                    detail = _first_line(test.error_message, 500) or "test failed"
                    lines.append(f"- FAILED `{test.name}`: {detail}")
            if not integration.parse_error and integration.returncode != 0 and not integration.tests:
                lines.append(f"- Vitest exited with code {integration.returncode}.")
        lines.append("")
    if result.ui_health is not None:
        lines.append("### Browser console and UI health")
        health = result.ui_health
        if health.ok:
            lines.append(f"Passed ({health.route_count} routes checked, no console errors/warnings or duplicate UI elements).")
        else:
            if health.parse_error:
                lines.append(f"- Probe error: {_first_line(health.parse_error)}")
            for issue in health.console_issues:
                lines.append(f"- `{issue.route}` {issue.kind}: {_first_line(issue.message)}")
            for issue in health.duplicate_issues:
                lines.append(f"- `{issue.route}` {issue.kind}: {_first_line(issue.message)}")
            if not health.issues and not health.parse_error:
                lines.append("- Browser probe failed without details.")
        lines.append("")
    if result.failure_reasons:
        lines.append("### Summary")
        for reason in result.failure_reasons:
            lines.append(f"- {reason}")
        lines.append("")
    lines.append(
        "Fix the failures above and re-run the QA sweeper; the story will be marked Done only when all checks pass."
    )
    return "\n".join(lines).strip() + "\n"


def evaluate_story(
    story: dict[str, Any],
    *,
    config: SweeperConfig,
    comments: Sequence[dict[str, Any]] | None = None,
    runner: Runner | None = None,
) -> StoryCheckResult:
    """Run visual, integration and browser checks for a single story."""
    identifier = str(story.get("identifier") or "")
    title = str(story.get("title") or "")
    routes = determine_affected_routes(story, comments)
    result = StoryCheckResult(identifier=identifier, title=title, routes=routes)

    if config.visual_enabled:
        result.visual = run_playwright_tests(
            web_repo=config.web_repo,
            config=config.visual_config,
            timeout=config.timeout_seconds,
            runner=runner,
        )
    if config.integration_enabled:
        result.integration = run_integration_tests(
            web_repo=config.web_repo,
            routes=routes,
            timeout=config.timeout_seconds,
            runner=runner,
        )
    if config.probe_enabled:
        try:
            preview = (
                _preview_server(Path(config.web_repo).expanduser(), config.base_url)
                if config.manage_preview_server
                else nullcontext()
            )
            with preview:
                result.ui_health = run_ui_health_probe(
                    web_repo=config.web_repo,
                    base_url=config.base_url,
                    routes=routes,
                    timeout=config.probe_timeout_seconds,
                    runner=runner,
                )
        except SweeperError as exc:
            result.ui_health = UiHealthResult(ok=False, parse_error=str(exc))

    result.failure_reasons = build_failure_reasons(
        visual=result.visual,
        integration=result.integration,
        ui_health=result.ui_health,
    )
    result.passed = not result.failure_reasons
    return result


def sweep_story(
    client: Any,
    story: dict[str, Any],
    *,
    config: SweeperConfig,
    runner: Runner | None = None,
    dry_run: bool = False,
) -> StoryCheckResult:
    """Evaluate one story and either mark it Done or keep it In Review with a comment."""
    identifier = str(story.get("identifier") or "")
    comments: list[dict[str, Any]] | None = None
    try:
        comments = client.list_comments(identifier) if hasattr(client, "list_comments") else None
    except Exception:
        comments = None
    try:
        result = evaluate_story(story, config=config, comments=comments, runner=runner)
    except Exception as exc:  # noqa: BLE001 — fail closed, keep In Review
        return StoryCheckResult(
            identifier=identifier,
            title=str(story.get("title") or ""),
            routes=determine_affected_routes(story, comments),
            passed=False,
            failure_reasons=[f"sweeper error: {exc}"],
            error=str(exc),
            dry_run=dry_run,
        )
    result.dry_run = dry_run
    if dry_run:
        return result

    if result.passed:
        try:
            submission_token = str(story.get("qa_submission_token") or "")
            if config.evidence_urls and submission_token and getattr(client, "qa_api_key", ""):
                client.submit_qa_pass(
                    identifier,
                    submission_token=submission_token,
                    evidence=config.evidence_urls,
                    reviewer=config.reviewer,
                )
            else:
                client.set_state(identifier, "Done")
            result.marked_done = True
        except Exception as exc:  # noqa: BLE001 — do not report a failed transition as pass
            result.passed = False
            result.error = str(exc)
            result.failure_reasons.append(f"could not mark story Done: {exc}")
            try:
                client.add_comment(
                    identifier,
                    build_failure_comment(result)
                    + f"\nQA checks passed but marking Done failed: {exc}\n",
                )
                result.comment_posted = True
            except Exception:
                pass
    else:
        comment = build_failure_comment(result)
        try:
            client.add_comment(identifier, comment)
            result.comment_posted = True
        except Exception as exc:  # noqa: BLE001
            result.error = str(exc)
    return result


def sweep_in_review(
    client: Any,
    *,
    config: SweeperConfig | None = None,
    runner: Runner | None = None,
    dry_run: bool = False,
    story_ids: Sequence[str] | None = None,
    stories: Sequence[dict[str, Any]] | None = None,
) -> list[StoryCheckResult]:
    """Sweep all In Review stories (or the requested subset)."""
    cfg = config or SweeperConfig()
    candidates = list(stories) if stories is not None else client.list_in_review_stories()
    wanted = {story_id.upper() for story_id in story_ids} if story_ids else None
    results: list[StoryCheckResult] = []
    for story in candidates:
        identifier = str(story.get("identifier") or "")
        if wanted is not None and identifier.upper() not in wanted:
            continue
        results.append(sweep_story(client, story, config=cfg, runner=runner, dry_run=dry_run))
    return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser():
    import argparse

    parser = argparse.ArgumentParser(
        description="Verify In Review stories with visual, integration and browser checks."
    )
    parser.add_argument("--story", action="append", default=[], help="Story identifier to sweep (repeatable)")
    parser.add_argument("--dry-run", action="store_true", help="Run checks but do not comment or change state")
    parser.add_argument("--web-repo", default=os.getenv("QA_SWEEPER_WEB_REPO", "~/code/vimalmenon.com/web"))
    parser.add_argument("--visual-config", default=DEFAULT_VISUAL_CONFIG)
    parser.add_argument("--base-url", default=os.getenv("QA_SWEEPER_BASE_URL", DEFAULT_BASE_URL))
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--skip-visual", action="store_true")
    parser.add_argument("--skip-integration", action="store_true")
    parser.add_argument("--skip-probe", action="store_true")
    parser.add_argument("--evidence-url", action="append", default=[])
    parser.add_argument("--mnemosyne-url", default=os.getenv("MNEMOSYNE_BASE_URL", DEFAULT_MNEMOSYNE_URL))
    parser.add_argument("--api-key", default=os.getenv("MNEMOSYNE_API_KEY", ""))
    parser.add_argument("--qa-api-key", default=os.getenv("MNEMOSYNE_QA_API_KEY", ""))
    parser.add_argument("--host-header", default=os.getenv("MNEMOSYNE_HOST_HEADER", DEFAULT_HOST_HEADER))
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON summary")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    config = SweeperConfig(
        web_repo=Path(args.web_repo).expanduser(),
        visual_config=args.visual_config,
        base_url=args.base_url,
        timeout_seconds=args.timeout,
        visual_enabled=not args.skip_visual,
        integration_enabled=not args.skip_integration,
        probe_enabled=not args.skip_probe,
        evidence_urls=list(args.evidence_url or []),
    )
    client = MnemosyneClient(
        base_url=args.mnemosyne_url,
        api_key=args.api_key,
        qa_api_key=args.qa_api_key,
        host_header=args.host_header,
    )
    try:
        results = sweep_in_review(
            client,
            config=config,
            dry_run=args.dry_run,
            story_ids=args.story or None,
        )
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": str(exc)}, indent=2) if args.json else f"QA sweeper failed: {exc}", file=sys.stderr)
        return 2

    summary: list[dict[str, Any]] = [
        {
            "identifier": result.identifier,
            "title": result.title,
            "passed": result.passed,
            "routes": result.routes,
            "failure_reasons": result.failure_reasons,
            "comment_posted": result.comment_posted,
            "marked_done": result.marked_done,
            "error": result.error,
        }
        for result in results
    ]
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        for entry in summary:
            status = "PASS" if entry["passed"] else "FAIL"
            print(f"{entry['identifier']}: {status} ({len(entry['routes'])} routes)")
            for reason in entry["failure_reasons"]:
                print(f"  - {reason}")
    return 0 if all(entry["passed"] for entry in summary) else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
