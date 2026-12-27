"""Tests for API endpoint verification in QA reviews."""

from __future__ import annotations

import pytest

from api_endpoint_verifier import (
    extract_api_calls_from_code,
    verify_endpoint_exists,
)


def test_extract_api_calls_fetch_with_method():
    """Test extracting fetch calls with explicit HTTP method."""
    code = """
    const response = await fetch('/api/v1/stories', {
        method: 'POST',
        body: JSON.stringify(data)
    });
    """
    calls = extract_api_calls_from_code(code)
    assert len(calls) == 1
    assert calls[0]["path"] == "/api/v1/stories"
    assert calls[0]["method"] == "POST"


def test_extract_api_calls_fetch_without_method():
    """Test extracting fetch calls without explicit method (defaults to GET)."""
    code = """
    const response = await fetch('/api/v1/stories/COM-1');
    """
    calls = extract_api_calls_from_code(code)
    assert len(calls) == 1
    assert calls[0]["path"] == "/api/v1/stories/COM-1"
    assert calls[0]["method"] == "GET"


def test_extract_api_calls_method_comments():
    """Test extracting HTTP method from comments."""
    code = """
    // GET /api/v1/stories
    // POST /api/v1/stories
    """
    calls = extract_api_calls_from_code(code)
    assert len(calls) == 2
    assert calls[0]["path"] == "/api/v1/stories"
    assert calls[0]["method"] == "GET"
    assert calls[1]["path"] == "/api/v1/stories"
    assert calls[1]["method"] == "POST"


def test_extract_api_calls_multiple():
    """Test extracting multiple API calls from code."""
    code = """
    const stories = await fetch('/api/v1/stories');
    const newStory = await fetch('/api/v1/stories', { method: 'POST' });
    await fetch('/api/v1/stories/COM-1', { method: 'DELETE' });
    """
    calls = extract_api_calls_from_code(code)
    assert len(calls) == 3
    paths_methods = [(c["path"], c["method"]) for c in calls]
    assert ("/api/v1/stories", "GET") in paths_methods
    assert ("/api/v1/stories", "POST") in paths_methods
    assert ("/api/v1/stories/COM-1", "DELETE") in paths_methods


def test_verify_endpoint_exists_success():
    """Test successful endpoint verification."""
    spec = {
        "paths": {
            "/api/v1/stories": {
                "get": {"summary": "List stories"},
                "post": {"summary": "Create story"},
            }
        }
    }
    exists, error = verify_endpoint_exists(spec, "/api/v1/stories", "GET")
    assert exists is True
    assert error == ""


def test_verify_endpoint_exists_path_not_found():
    """Test endpoint verification when path doesn't exist."""
    spec = {
        "paths": {
            "/api/v1/stories": {
                "get": {"summary": "List stories"},
            }
        }
    }
    exists, error = verify_endpoint_exists(spec, "/api/v1/epics", "GET")
    assert exists is False
    assert "not found" in error


def test_verify_endpoint_exists_method_not_supported():
    """Test endpoint verification when method is not supported."""
    spec = {
        "paths": {
            "/api/v1/stories": {
                "get": {"summary": "List stories"},
                "delete": {"summary": "Delete story"},
            }
        }
    }
    exists, error = verify_endpoint_exists(spec, "/api/v1/stories", "POST")
    assert exists is False
    assert "not supported" in error
    assert "GET" in error
    assert "DELETE" in error


def test_verify_endpoint_exists_normalizes_path():
    """Test that path normalization works (removes trailing slash)."""
    spec = {
        "paths": {
            "/api/v1/stories": {
                "get": {"summary": "List stories"},
            }
        }
    }
    exists, error = verify_endpoint_exists(spec, "/api/v1/stories/", "GET")
    assert exists is True
    assert error == ""


def test_verify_endpoint_exists_case_insensitive_method():
    """Test that method matching is case-insensitive."""
    spec = {
        "paths": {
            "/api/v1/stories": {
                "get": {"summary": "List stories"},
            }
        }
    }
    exists, error = verify_endpoint_exists(spec, "/api/v1/stories", "get")
    assert exists is True
    assert error == ""
