#!/usr/bin/env python3
"""Migrate qa-gap-analysis.md content to DB records (COM-29).

This script reads the static qa-gap-analysis.md file and creates QA gap
records in the issues table with labels type:qa-gap and gap:<category>.
"""

import json
import sys
from pathlib import Path

import httpx

# Configuration
MNEMOSYNE_URL = "http://localhost:8003"  # Mnemosyne service URL
MNEMOSYNE_API_KEY = ""  # Set via environment or command line
QA_GAP_TYPE_LABEL = "type:qa-gap"

# QA gaps extracted from qa-gap-analysis.md
QA_GAPS_FROM_MD = [
    {
        "title": "API Endpoint Verification",
        "category": "api-contract",
        "severity": "high",
        "description": """When QA passes all stories but the user reports "something is wrong", the gap is almost always in what was tested, not how it was tested.

## What happened
- EpicDetailPage and WorkStoryDetailPage called `GET /po/story/{identifier}`
- The endpoint exists in the OpenAPI spec but only supports DELETE, not GET
- Result: "Error loading epic" for every epic
- All unit tests passed (they mocked `fetch` and never hit the real endpoint)
- QA agent (COM-13) signed off without checking the endpoint

## Why QA missed it
1. Tests are UI-only mocks — verified loading spinner, error alert, breadcrumb rendering, but never verified the actual API endpoint exists or returns data
2. No OpenAPI spec check — QA didn't verify `GET /po/story/{identifier}` exists
3. No integration testing — QA focused on code quality (accessibility, responsive design) but never exercised actual API calls against a running backend
4. No API contract testing — no test validates frontend API calls match the backend's actual endpoints

## Prevention procedure
Before signing off on any page that calls an API:
1. Check the OpenAPI spec for the endpoint and HTTP method
2. Verify the HTTP method exists (GET vs DELETE vs POST)
3. Test with curl using a real Cognito token
4. Verify the response schema matches frontend expectations""",
        "prevention_procedure": """Before signing off on any page that calls an API:
1. Check the OpenAPI spec: curl -s https://hestia.completeautomate.com/openapi.json | python3 -c "import sys,json; paths=json.load(sys.stdin)['paths']; [print(p, list(paths[p].keys())) for p in sorted(paths.keys()) if 'endpoint' in p]"
2. Verify the HTTP method exists (GET vs DELETE vs POST)
3. Test with curl using a real Cognito token
4. Verify the response schema matches frontend expectations""",
    },
    {
        "title": "Information Architecture",
        "category": "information-architecture",
        "severity": "medium",
        "description": """## What happened
- The Work page showed a simple list of epics with no progress indicators
- User had to click into each epic to see "6/6 done" status
- No visual progress bar, no status breakdown pills, no expandable cards
- UX designer (COM-9) signed off without considering information density

## Why QA missed it
1. Narrow scope definition — UX review focused on "responsive design and accessibility" but didn't consider information architecture
2. No reference implementation review — didn't look at how Jira, Linear, or Asana handle epic views
3. Missing user persona consideration — didn't consider the manager persona who needs to see epic health at a glance
4. No "forest for the trees" test — didn't ask "can I see epic health without clicking?"

## Prevention procedure
Before signing off on any dashboard or list view:
1. Information density test: Can a manager see the key metrics without clicking?
2. Reference implementation review: Look at 2-3 competing products
3. User persona check: Design for at least 3 personas (manager, developer, stakeholder)
4. Competitive analysis: Review Jira, Linear, Asana, etc. before designing""",
        "prevention_procedure": """Before signing off on any dashboard or list view:
1. Information density test: Can a manager see the key metrics without clicking?
   - Completion ratio visible on card? (not hidden behind a click)
   - Blocked items visible at a glance? (status pills)
   - Overall progress visible without drilling down? (progress bar)
2. Reference implementation review: Look at 2-3 competing products. Document their patterns. Adapt the best ones.
3. User persona check: Design for at least 3 personas:
   - Manager/PO: needs health at a glance
   - Developer: needs individual item details
   - Stakeholder: needs overall progress without drilling down
4. Competitive analysis: Review Jira, Linear, Asana, etc. before designing.""",
    },
    {
        "title": "Authentication Pattern Mismatch",
        "category": "authentication",
        "severity": "high",
        "description": """## What happened
- WorkPage, EpicDetailPage, WorkStoryDetailPage used `localStorage.getItem('access_token')`
- The rest of the admin UI uses `fetchAuthSession()` from AWS Amplify
- Result: API calls sent no token (or stale token), got 401 "Not authenticated"
- Unit tests passed because they mocked `fetch`

## Why QA missed it
1. No consistency check — didn't verify the authentication pattern matches the rest of the codebase
2. Mocked tests hide auth bugs — unit tests mock `fetch` and never verify the token is actually sent
3. No integration test with real auth — didn't test with a real Cognito session

## Prevention procedure
When adding API calls to a new page:
1. Check how existing pages authenticate: grep -r "fetchAuthSession|localStorage.*token" src/pages/
2. Use the same pattern (in this codebase: fetchAuthSession() from aws-amplify/auth)
3. Never use localStorage.getItem('access_token') — AWS Amplify stores tokens differently
4. Test with a real Cognito session in the browser, not just mocked fetch""",
        "prevention_procedure": """When adding API calls to a new page:
1. Check how existing pages authenticate: grep -r "fetchAuthSession\\|localStorage.*token" src/pages/
2. Use the same pattern (in this codebase: fetchAuthSession() from aws-amplify/auth)
3. Never use localStorage.getItem('access_token') — AWS Amplify stores tokens differently
4. Test with a real Cognito session in the browser, not just mocked fetch""",
    },
    {
        "title": "Epic-Level QA Missing",
        "category": "epic-level",
        "severity": "medium",
        "description": """## What happened
- All child stories of an epic passed QA individually
- But the epic as a whole didn't achieve its goal
- Example: migration epic with 5 stories (deploy PostgreSQL, migrate data, switch backend, retire old DB, re-tune timeouts) — all 5 stories marked Done, but the PostgreSQL StateSet was never actually deployed

## Why QA missed it
1. Story-level QA only — QA reviews individual stories via /qa-review, not epics
2. No epic acceptance criteria — epics have no acceptance_criteria field to verify against
3. No automated epic-level check — no check that "all children Done" means the epic is complete

## Prevention procedure
When reviewing an epic:
1. Check epic-level outcome: Did the epic achieve its goal, not just did all children pass?
2. Verify the actual system state: If the epic was "deploy PostgreSQL", is PostgreSQL actually running?
3. Don't assume story-level QA = epic success: Story-level QA verifies code changes, not system outcomes""",
        "prevention_procedure": """When reviewing an epic:
1. Check epic-level outcome: Did the epic achieve its goal, not just did all children pass?
2. Verify the actual system state: If the epic was "deploy PostgreSQL", is PostgreSQL actually running?
3. Don't assume story-level QA = epic success: Story-level QA verifies code changes, not system outcomes""",
    },
]


def severity_to_priority(severity: str) -> int:
    """Convert severity to Linear priority (0=None, 1=Urgent, 2=High, 3=Medium, 4=Low)."""
    mapping = {
        "critical": 1,
        "high": 2,
        "medium": 3,
        "low": 4,
    }
    return mapping.get(severity, 3)


def build_description_with_metadata(gap: dict) -> str:
    """Build description with embedded metadata."""
    metadata = {
        "category": gap["category"],
        "severity": gap["severity"],
        "discovered_in_story": gap.get("discovered_in_story"),
        "prevention_procedure": gap.get("prevention_procedure", ""),
        "resolved_in_story": gap.get("resolved_in_story"),
    }

    metadata_json = json.dumps(metadata, indent=2)
    return f"{gap['description']}\n\n<!-- QA_GAP_METADATA\n{metadata_json}\n-->"


def create_qa_gap(gap: dict, api_key: str, base_url: str) -> dict:
    """Create a QA gap in Mnemosyne."""
    labels = [
        QA_GAP_TYPE_LABEL,
        f"gap:{gap['category']}",
        "profile:admin",  # Required profile label
    ]

    full_description = build_description_with_metadata(gap)

    payload = {
        "title": f"[QA Gap] {gap['title']}",
        "description": full_description,
        "priority": severity_to_priority(gap["severity"]),
        "labels": labels,
    }

    headers = {
        "X-API-Key": api_key,
        "Content-Type": "application/json",
    }

    response = httpx.post(
        f"{base_url}/api/v1/issues",
        headers=headers,
        json=payload,
        timeout=30.0,
    )

    if not 200 <= response.status_code < 300:
        raise RuntimeError(
            f"Failed to create QA gap: {response.status_code} {response.text}"
        )

    return response.json()


def main():
    """Run the migration."""
    import os

    api_key = os.environ.get("MNEMOSYNE_API_KEY", MNEMOSYNE_API_KEY)
    base_url = os.environ.get("MNEMOSYNE_URL", MNEMOSYNE_URL)

    if not api_key:
        print("Error: MNEMOSYNE_API_KEY not set", file=sys.stderr)
        sys.exit(1)

    print(f"Migrating {len(QA_GAPS_FROM_MD)} QA gaps from qa-gap-analysis.md to DB...")
    print(f"Target: {base_url}")
    print()

    created = 0
    failed = 0

    for gap in QA_GAPS_FROM_MD:
        try:
            result = create_qa_gap(gap, api_key, base_url)
            identifier = result.get("identifier", "unknown")
            print(f"✓ Created QA gap: {gap['title']} ({identifier})")
            created += 1
        except Exception as exc:
            print(f"✗ Failed to create QA gap: {gap['title']} - {exc}")
            failed += 1

    print()
    print(f"Migration complete: {created} created, {failed} failed")

    if failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
