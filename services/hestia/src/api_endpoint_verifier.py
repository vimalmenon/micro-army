"""API endpoint verification for QA reviews.

Verifies that API endpoints referenced in story code exist in the OpenAPI spec
and that HTTP methods match.
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)


async def fetch_openapi_spec() -> dict[str, Any] | None:
    """Fetch the OpenAPI spec from Hestia."""
    try:
        # Import here to avoid circular imports
        from main import custom_openapi
        return custom_openapi()
    except Exception as exc:
        logger.warning("Failed to fetch OpenAPI spec: %s", exc)
        return None


def extract_api_calls_from_code(code: str) -> list[dict[str, str]]:
    """Extract API endpoint calls from code.
    
    Looks for patterns like:
    - fetch('/api/v1/endpoint')
    - fetch('/api/v1/endpoint', { method: 'POST' })
    - GET /api/v1/endpoint
    - POST /api/v1/endpoint
    
    Returns list of {'path': '/api/v1/endpoint', 'method': 'GET'}
    """
    calls = []
    
    # Pattern for fetch() calls with explicit method
    fetch_with_method = re.findall(
        r"fetch\(['\"]([^'\"]+)['\"][^}]*method:\s*['\"](\w+)['\"]",
        code,
        re.IGNORECASE | re.DOTALL,
    )
    for path, method in fetch_with_method:
        calls.append({"path": path, "method": method.upper()})
    
    # Pattern for fetch() calls without explicit method (defaults to GET)
    fetch_no_method = re.findall(
        r"fetch\(['\"]([^'\"]+)['\"]\s*\)",
        code,
    )
    for path in fetch_no_method:
        # Skip if this exact path+method combination already exists
        if not any(c["path"] == path and c["method"] == "GET" for c in calls):
            calls.append({"path": path, "method": "GET"})
    
    # Pattern for HTTP method comments like "GET /api/v1/endpoint"
    method_comments = re.findall(
        r"\b(GET|POST|PUT|PATCH|DELETE)\s+(/[^\s]+)",
        code,
        re.IGNORECASE,
    )
    for method, path in method_comments:
        if not any(c["path"] == path and c["method"] == method.upper() for c in calls):
            calls.append({"path": path, "method": method.upper()})
    
    return calls


def verify_endpoint_exists(
    spec: dict[str, Any], path: str, method: str
) -> tuple[bool, str]:
    """Verify that an endpoint exists in the OpenAPI spec.
    
    Returns (exists, error_message)
    """
    paths = spec.get("paths", {})
    
    # Normalize path (remove trailing slash)
    path = path.rstrip("/")
    
    # Check if path exists
    if path not in paths:
        return False, f"Path {path} not found in OpenAPI spec"
    
    path_item = paths[path]
    method_lower = method.lower()
    
    # Check if method exists for this path
    if method_lower not in path_item:
        available_methods = [m.upper() for m in path_item.keys() if m != "parameters"]
        return False, f"Method {method} not supported for {path}. Available: {', '.join(available_methods)}"
    
    return True, ""


async def verify_story_endpoints(code: str) -> dict[str, Any]:
    """Verify all API endpoints in story code exist in OpenAPI spec.
    
    Returns:
        {
            'verified': True/False,
            'endpoints_checked': int,
            'mismatches': [{'path': str, 'method': str, 'error': str}]
        }
    """
    spec = await fetch_openapi_spec()
    if not spec:
        return {
            "verified": False,
            "endpoints_checked": 0,
            "mismatches": [],
            "error": "Could not fetch OpenAPI spec",
        }
    
    endpoints = extract_api_calls_from_code(code)
    if not endpoints:
        return {
            "verified": True,
            "endpoints_checked": 0,
            "mismatches": [],
            "message": "No API endpoints found in code",
        }
    
    mismatches = []
    for endpoint in endpoints:
        exists, error = verify_endpoint_exists(spec, endpoint["path"], endpoint["method"])
        if not exists:
            mismatches.append({
                "path": endpoint["path"],
                "method": endpoint["method"],
                "error": error,
            })
    
    return {
        "verified": len(mismatches) == 0,
        "endpoints_checked": len(endpoints),
        "mismatches": mismatches,
    }
