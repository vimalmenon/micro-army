import importlib.util
import io
import json
import sqlite3
from contextlib import closing
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest
from grooming import format_clarification_comment

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "unblock_apollo_blocked_children.py"
)
spec = importlib.util.spec_from_file_location(SCRIPT.stem, SCRIPT)
cleanup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cleanup)

QUESTION = (
    "Apollo analysis is unavailable; confirm scope, acceptance criteria, "
    "and affected files before grooming or splitting."
)
COMMENT = format_clarification_comment([QUESTION])
OTHER = format_clarification_comment(["What is the scope?"])


def issue(identifier="COM-1", **changes):
    return {
        "identifier": identifier,
        "state": "Blocked",
        "parent": "COM-100",
        "description": "Notes\n\n## Acceptance criteria\n- Works\n\n## Test Plan\nTest it",
        "created_at": "2026-12-17T00:00:00Z",
        **changes,
    }


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, True),
        ({"state": " bLOCKED "}, True),
        ({"state": "Todo"}, False),
        ({"parent": None}, False),
        ({"parent": " "}, False),
        ({"description": "No criteria"}, False),
        ({"description": "## Acceptance criteria\n \n## Test Plan\nTest it"}, False),
        ({"description": "## 2. ACCEPTANCE Criteria\r\n- Works\r\n"}, True),
    ],
)
def test_candidate_requires_blocked_child_with_criteria(changes, expected):
    assert cleanup.is_base_candidate(issue(**changes)) is expected


@pytest.mark.parametrize(
    ("created_at", "since", "expected"),
    [
        ("2026-12-17T00:00:00Z", "2026-12-17", True),
        ("2026-12-16T23:59:59Z", "2026-12-17", False),
        ("2026-12-17T08:00:00+08:00", "2026-12-17T00:00:00Z", True),
        ("2026-12-17T00:00:00", "2026-12-17T00:00:01Z", False),
        ("2026-12-17", "2026-12-17T00:00:00Z", True),
        ("not-a-date", "2026-12-17", False),
        (123, "2026-12-17", False),
        (None, "2026-12-17", False),
    ],
)
def test_since_compares_iso_timestamps(created_at, since, expected):
    assert (
        cleanup.is_base_candidate(issue(created_at=created_at), since=since) is expected
    )


@pytest.mark.parametrize(
    ("comments", "expected"),
    [
        ([], False),
        ([QUESTION], False),
        ([COMMENT], True),
        ([format_clarification_comment([QUESTION.upper().replace(" ", " \t ")])], True),
        (
            [format_clarification_comment([f"{QUESTION} Also confirm the owner."])],
            False,
        ),
        ([format_clarification_comment([QUESTION, "Who owns this?"])], False),
        ([format_clarification_comment([QUESTION, QUESTION])], False),
        ([COMMENT, OTHER], False),
        ([COMMENT, OTHER.replace("Open questions:", "")], False),
        ([OTHER, COMMENT, "Unrelated discussion"], True),
    ],
)
def test_latest_clarification_must_have_one_exact_question(comments, expected):
    assert cleanup.has_sole_missing_analysis_question(comments) is expected


def response(payload=None, status=200):
    result = io.BytesIO(json.dumps(payload).encode() if payload is not None else b"")
    result.status = status
    return result


def comments_response(*bodies):
    return response(
        {"items": [{"body": body} for body in bodies], "total": len(bodies)}
    )


@pytest.fixture(autouse=True)
def config(monkeypatch):
    monkeypatch.setenv("MNEMOSYNE_API_KEY", "test-secret")
    monkeypatch.setenv("MNEMOSYNE_SVC_URL", "http://mnemosyne.test/")
    monkeypatch.setenv("MNEMOSYNE_HOST_HEADER", "mnemosyne.ingress.test")


@pytest.mark.parametrize("args", [[], ["--dry-run"]])
def test_dry_run_paginates_without_posting(monkeypatch, capsys, args):
    offsets = []
    checked = []

    def open_url(request, *, timeout):
        assert request.get_method() == "GET"
        assert request.data is None
        assert request.get_header("X-api-key") == "test-secret"
        assert request.get_header("Content-type") == "application/json"
        assert request.get_header("Host") == "mnemosyne.ingress.test"
        assert request.get_header("X-actor") == "elara"
        url = urlsplit(request.full_url)
        assert url.netloc == "mnemosyne.test"
        if url.path.endswith("/comments"):
            identifier = url.path.split("/")[-2]
            checked.append(identifier)
            return (
                comments_response(COMMENT)
                if identifier == "COM-1"
                else comments_response(COMMENT, OTHER)
            )
        assert url.path == "/api/v1/issues"
        query = parse_qs(url.query)
        assert query["state"] == ["Blocked"]
        assert query["limit"] == ["250"]
        (offset,) = query["offset"]
        offsets.append(offset)
        if offset == "0":
            return response({"items": [issue()], "next_cursor": "250"})
        return response(
            {
                "items": [issue("COM-2"), issue("COM-3", parent=None)],
                "next_cursor": None,
            }
        )

    monkeypatch.setattr(cleanup, "open_url", open_url)
    assert cleanup.main(args) == 0
    assert offsets == ["0", "250", "0", "250"]
    assert checked == ["COM-1", "COM-2"]
    out, err = capsys.readouterr()
    assert out.splitlines() == ["1 candidate(s) (dry run)", "COM-1"]
    assert err == ""
    assert "test-secret" not in out + err


def test_apply_confirms_todo_and_second_run_has_no_candidates(monkeypatch, capsys):
    remaining = {"COM-1": issue()}
    requests = []

    def open_url(request, *, timeout):
        url = urlsplit(request.full_url)
        assert url.netloc == "explicit.test"
        assert request.get_header("X-api-key") == "explicit-key"
        assert request.get_header("Host") == "explicit-host"
        requests.append((request.get_method(), url.path))
        if url.path == "/api/v1/issues":
            return response({"items": list(remaining.values())})
        if url.path.endswith("/comments"):
            return comments_response(COMMENT)
        if request.get_method() == "POST":
            assert json.loads(request.data) == {
                "state": "Todo",
                "expected_state": "Blocked",
            }
            del remaining["COM-1"]
            return response(status=204)
        return response({"state": "Todo"})

    monkeypatch.setattr(cleanup, "open_url", open_url)
    args = [
        "--apply",
        "--base-url",
        "http://explicit.test",
        "--api-key",
        "explicit-key",
        "--host-header",
        "explicit-host",
    ]
    assert cleanup.main(args) == cleanup.main(args) == 0
    assert requests == [
        ("GET", "/api/v1/issues"),
        ("GET", "/api/v1/issues"),
        ("GET", "/api/v1/issues/COM-1/comments"),
        ("POST", "/api/v1/issues/COM-1/state"),
        ("GET", "/api/v1/issues/COM-1"),
        ("GET", "/api/v1/issues"),
        ("GET", "/api/v1/issues"),
    ]
    out, err = capsys.readouterr()
    assert "Applied: 1; failures: 0" in out
    assert "0 candidate(s)" in out
    assert "explicit-key" not in out + err


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        ("http_error", "HTTP 403"),
        ("conflict", "HTTP 409"),
        ("incomplete", "protocol error"),
        ("non_2xx", "HTTP 503"),
        ("wrong_state", "did not confirm the Todo state"),
    ],
)
def test_apply_reports_failure_and_continues(monkeypatch, capsys, failure, message):
    posted = []

    def open_url(request, *, timeout):
        if request.get_method() == "GET":
            if request.full_url.endswith("/comments"):
                return comments_response(COMMENT)
            return response({"items": [issue(), issue("COM-2")]})
        identifier = urlsplit(request.full_url).path.split("/")[-2]
        posted.append(identifier)
        if identifier == "COM-2":
            return response({"state": "Todo"})
        if failure in ("http_error", "conflict"):
            code = 409 if failure == "conflict" else 403
            raise HTTPError(request.full_url, code, "denied", None, io.BytesIO())
        if failure == "incomplete":

            class TruncatedResponse(io.BytesIO):
                status = 200

                def read(self):
                    raise IncompleteRead(b'{"state"', 8)

            return TruncatedResponse()
        if failure == "non_2xx":
            return response(status=503)
        return response({"state": "Blocked"})

    monkeypatch.setattr(cleanup, "open_url", open_url)
    assert cleanup.main(["--apply"]) == 1
    assert posted == ["COM-1", "COM-2"]
    out, err = capsys.readouterr()
    assert "Applied: 1; failures: 1" in out
    assert "COM-1:" in err and message in err


def test_failed_second_page_prevents_all_writes(monkeypatch, capsys):
    def open_url(request, *, timeout):
        assert request.get_method() == "GET"
        if request.full_url.endswith("offset=0"):
            return response({"items": [issue()], "next_cursor": "250"})
        raise HTTPError(request.full_url, 502, "upstream failed", None, io.BytesIO())

    monkeypatch.setattr(cleanup, "open_url", open_url)
    assert cleanup.main(["--apply"]) == 1
    assert (
        "Could not select candidates: GET failed: HTTP 502" in capsys.readouterr().err
    )


def test_duplicate_identifier_across_pages_prevents_all_writes(monkeypatch, capsys):
    def open_url(request, *, timeout):
        assert request.get_method() == "GET"
        if request.full_url.endswith("offset=0"):
            return response({"items": [issue()], "next_cursor": "250"})
        return response({"items": [issue("COM-2"), issue()]})

    monkeypatch.setattr(cleanup, "open_url", open_url)
    assert cleanup.main(["--apply"]) == 1
    assert (
        "Duplicate identifier in Blocked issue list: COM-1" in capsys.readouterr().err
    )


@pytest.mark.parametrize("stable", [False, True])
def test_snapshot_retries_when_identifier_order_changes(monkeypatch, capsys, stable):
    scans = []
    posts = []

    def open_url(request, *, timeout):
        path = urlsplit(request.full_url).path
        if path == "/api/v1/issues":
            identifiers = ["COM-1", "COM-2"]
            if len(scans) % 2 and (not stable or len(scans) == 1):
                identifiers.reverse()
            scans.append(identifiers)
            return response(
                {"items": [issue(identifier) for identifier in identifiers]}
            )
        assert stable and len(scans) == 4
        if path.endswith("/comments"):
            return comments_response(COMMENT)
        assert request.get_method() == "POST"
        posts.append(path.split("/")[-2])
        return response({"state": "Todo"})

    monkeypatch.setattr(cleanup, "open_url", open_url)
    assert cleanup.main(["--apply"]) == (0 if stable else 1)
    if stable:
        assert posts == ["COM-1", "COM-2"]
    else:
        assert len(scans) == 6
        assert not posts
        assert "Blocked issue list changed during scan" in capsys.readouterr().err


@pytest.mark.parametrize("lookup_error", [None, "http", "invalid"])
def test_apply_requires_verified_comments_before_any_write(
    monkeypatch, capsys, lookup_error
):
    def open_url(request, *, timeout):
        assert request.get_method() == "GET"
        path = urlsplit(request.full_url).path
        if path == "/api/v1/issues":
            return response({"items": [issue(), issue("COM-2")]})
        if path.endswith("/COM-1/comments"):
            return comments_response(COMMENT) if lookup_error else comments_response()
        if lookup_error == "http":
            raise HTTPError(
                request.full_url, 502, "upstream failed", None, io.BytesIO()
            )
        if lookup_error == "invalid":
            return response({"items": [{"body": None}]})
        return comments_response(COMMENT, OTHER)

    monkeypatch.setattr(cleanup, "open_url", open_url)
    assert cleanup.main(["--apply"]) == int(lookup_error is not None)
    out, err = capsys.readouterr()
    if lookup_error:
        assert not out
        assert "Could not select candidates" in err
    else:
        assert "Applied: 0; failures: 0" in out
        assert err == ""


def test_sqlite_requires_matching_comment_for_each_issue(monkeypatch, tmp_path, capsys):
    path = tmp_path / "issue comments.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE issue_comments (id TEXT PRIMARY KEY, issue_id TEXT, body TEXT, created_at TEXT)"
        )
        db.executemany(
            "INSERT INTO issue_comments VALUES (?, ?, ?, ?)",
            [
                ("1", "COM-1", COMMENT, "2026-12-17"),
                ("9", "COM-1", OTHER, "2026-12-16"),
                ("3", "COM-2", OTHER, "2026-12-17"),
                ("2", "COM-2", COMMENT, "2026-12-17"),
                ("4", "COM-9", COMMENT, "2026-12-17"),
            ],
        )
    monkeypatch.setattr(
        cleanup,
        "list_blocked_issues",
        lambda *_: [issue(), issue("COM-2"), issue("COM-3")],
    )
    monkeypatch.setattr(
        cleanup, "open_url", lambda *a, **k: pytest.fail("unexpected HTTP call")
    )
    assert cleanup.main(["--db", str(path), "--since", "2026-12-17"]) == 0
    out, err = capsys.readouterr()
    assert out.splitlines() == ["1 candidate(s) (dry run)", "COM-1"]
    assert err == ""


def test_unavailable_database_fails_without_heuristic_fallback(tmp_path, capsys):
    path = tmp_path / "missing.db"
    assert cleanup.main(["--apply", "--db", str(path)]) == 1
    assert "Could not select candidates" in capsys.readouterr().err
    assert not path.exists()


def test_invalid_since_is_cli_error(capsys):
    with pytest.raises(SystemExit) as exc:
        cleanup.main(["--since", "yesterday"])
    assert exc.value.code == 2
    assert "--since must be an ISO date or datetime" in capsys.readouterr().err
