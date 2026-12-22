import asyncio
from unittest.mock import AsyncMock, patch

import capture_jobs
import main
import pytest
from fastapi.testclient import TestClient
from viewport_coverage import compute_viewport_coverage
from viewports import (
    DEFAULT_VIEWPORTS,
    expand_viewport_matrix,
    normalize_profile,
    parse_profile_viewports,
    viewport_sizes,
    website_for_profile,
)


@pytest.fixture(autouse=True)
def clear_matrix_env(monkeypatch):
    monkeypatch.delenv("ARGUS_PROFILE_VIEWPORTS", raising=False)


@pytest.fixture
def client():
    with TestClient(main.app) as client:
        yield client


def _capture(
    capture_id,
    *,
    website="admin",
    viewport="desktop",
    source_url="https://app.test/dashboard",
    scene="Dashboard",
    status="done",
    created_at="2026-12-01T00:00:00Z",
    **extra,
):
    return {
        "id": capture_id,
        "name": f"{capture_id}.png",
        "scene": scene,
        "website": website,
        "viewport": viewport,
        "scope": "screen",
        "source_url": source_url,
        "created_at": created_at,
        "capture_status": status,
        **extra,
    }


def test_default_matrix_and_profile_expansion():
    matrix = expand_viewport_matrix("admin")
    assert [(item["name"], item["width"], item["height"]) for item in matrix] == [
        ("mobile", 375, 812),
        ("tablet", 768, 1024),
        ("desktop", 1440, 900),
    ]
    assert expand_viewport_matrix("complete-automate") == [
        dict(item) for item in DEFAULT_VIEWPORTS
    ]
    assert normalize_profile(" Vimal-Menon ") == "vimalmenon"
    assert normalize_profile("completeautomate") == "completeautomate"
    assert normalize_profile("default") == "admin"
    assert website_for_profile("vimalmenon") == "vimal-menon"
    assert website_for_profile("completeautomate") == "complete-automate"

    overrides = {
        "admin": [
            {"name": "wide", "width": 1920, "height": 1080},
            {"name": "mobile", "width": 360, "height": 800},
        ],
        "vimalmenon": ["tablet", {"name": "fold", "width": 280, "height": 653}],
    }
    admin = expand_viewport_matrix("admin", overrides=overrides)
    assert [item["name"] for item in admin] == ["mobile", "tablet", "desktop", "wide"]
    assert admin[0] == {"name": "mobile", "width": 360, "height": 800}
    assert admin[-1] == {"name": "wide", "width": 1920, "height": 1080}
    vimal = expand_viewport_matrix("vimalmenon", overrides=overrides)
    assert [item["name"] for item in vimal] == ["mobile", "tablet", "desktop", "fold"]
    assert vimal[1] == {"name": "tablet", "width": 768, "height": 1024}
    assert viewport_sizes("admin", overrides=overrides)["wide"]["width"] == 1920


def test_profile_matrix_from_environment_and_validation(monkeypatch):
    monkeypatch.setenv(
        "ARGUS_PROFILE_VIEWPORTS",
        '{"completeautomate": [{"name": "wide", "width": 1920, "height": 1080}]}',
    )
    matrix = expand_viewport_matrix("completeautomate")
    assert [item["name"] for item in matrix] == ["mobile", "tablet", "desktop", "wide"]
    assert expand_viewport_matrix("admin")[-1]["name"] == "desktop"

    assert parse_profile_viewports({}) == {}
    with pytest.raises(ValueError, match="valid JSON"):
        parse_profile_viewports("{bad")
    with pytest.raises(ValueError, match="must be an object"):
        parse_profile_viewports([])
    with pytest.raises(ValueError, match="must be a list"):
        parse_profile_viewports({"admin": {"name": "wide"}})
    with pytest.raises(ValueError, match="duplicate viewport"):
        parse_profile_viewports(
            {
                "admin": [
                    {"name": "wide", "width": 1920, "height": 1080},
                    {"name": "wide", "width": 1920, "height": 1080},
                ]
            }
        )
    with pytest.raises(ValueError, match="unknown viewport"):
        expand_viewport_matrix("admin", overrides={"admin": ["ultrawide"]})
    with pytest.raises(ValueError, match="name is required"):
        expand_viewport_matrix(
            "admin", overrides={"admin": [{"width": 100, "height": 100}]}
        )
    with pytest.raises(ValueError, match="positive"):
        expand_viewport_matrix(
            "admin", overrides={"admin": [{"name": "x", "width": 0, "height": 10}]}
        )
    with pytest.raises(ValueError, match="integers"):
        expand_viewport_matrix(
            "admin", overrides={"admin": [{"name": "x", "width": "wide", "height": 10}]}
        )


def test_build_matrix_capture_jobs_parameters_per_viewport():
    ids = {"mobile": "shot-m", "tablet": "shot-t", "desktop": "shot-d"}
    jobs = capture_jobs.build_matrix_capture_jobs(
        ids, "https://app.test/dashboard", "completeautomate", scene="Dashboard"
    )
    assert len(jobs) == 3
    by_name = {job["metadata"]["labels"]["screenshot"]: job for job in jobs}
    assert by_name["shot-m"]["metadata"]["name"] == "capture-shot-m"
    assert by_name["shot-m"]["metadata"]["labels"]["app"] == "capture"
    expected = {
        "shot-m": ("mobile", "375", "812"),
        "shot-t": ("tablet", "768", "1024"),
        "shot-d": ("desktop", "1440", "900"),
    }
    for shot_id, (viewport, width, height) in expected.items():
        args = by_name[shot_id]["spec"]["template"]["spec"]["containers"][0]["args"]
        assert args[args.index("--viewport") + 1] == viewport
        assert args[args.index("--viewport-width") + 1] == width
        assert args[args.index("--viewport-height") + 1] == height
        assert args[args.index("--website") + 1] == "complete-automate"
        assert args[args.index("--scene") + 1] == "Dashboard"
    with pytest.raises(
        ValueError, match="screenshot_id required for viewport 'tablet'"
    ):
        capture_jobs.build_matrix_capture_jobs(
            {"mobile": "shot-m", "desktop": "shot-d"},
            "https://app.test/dashboard",
            "admin",
        )
    with pytest.raises(ValueError, match="must be provided together"):
        capture_jobs.build_capture_job(
            "shot-x", "https://app.test", viewport="mobile", viewport_width=375
        )
    custom = capture_jobs.build_matrix_capture_jobs(
        {"mobile": "m", "tablet": "t", "desktop": "d", "wide": "w"},
        "https://app.test/dashboard",
        "admin",
        profile_viewports={"admin": [{"name": "wide", "width": 1920, "height": 1080}]},
    )
    assert len(custom) == 4
    wide_args = custom[-1]["spec"]["template"]["spec"]["containers"][0]["args"]
    assert wide_args[wide_args.index("--viewport") + 1] == "wide"
    assert wide_args[wide_args.index("--viewport-width") + 1] == "1920"
    assert wide_args[wide_args.index("--viewport-height") + 1] == "1080"


def test_coverage_fixture_captures_missing_listing_and_statuses():
    captures = [
        _capture("dash-d", viewport="desktop", status="done"),
        _capture(
            "dash-m",
            viewport="mobile",
            status=None,
            created_at="2026-12-02T00:00:00Z",
        ),
        _capture(
            "dash-m-old",
            viewport="mobile",
            status="failed",
            created_at="2026-11-01T00:00:00Z",
        ),
        _capture(
            "dash-d-dup",
            viewport="Desktop",
            status="done",
            created_at="2026-12-03T00:00:00Z",
        ),
        _capture(
            "settings-d",
            viewport="desktop",
            source_url="https://app.test/settings/",
            scene="Settings",
        ),
        _capture(
            "settings-m",
            viewport="mobile",
            source_url="https://app.test/settings",
            scene="Settings",
            status="failed",
        ),
        _capture(
            "settings-t",
            viewport="tablet",
            source_url="https://app.test/settings",
            scene="Settings",
            status="pending",
        ),
        _capture(
            "other-profile",
            website="vimal-menon",
            viewport="tablet",
            source_url="https://portfolio.test",
            scene="Portfolio",
        ),
        _capture(
            "unknown-viewport",
            viewport="watch",
            source_url="https://app.test/dashboard",
            status="done",
        ),
    ]
    report = compute_viewport_coverage(captures, "admin")
    assert report["profile"] == "admin"
    assert report["viewport_names"] == ["mobile", "tablet", "desktop"]
    assert [screen["screen"] for screen in report["screens"]] == [
        "Dashboard",
        "Settings",
    ]
    dash, settings = report["screens"]
    assert dash["screen_id"] == "url:https://app.test/dashboard"
    assert dash["viewports"] == {"mobile": True, "tablet": False, "desktop": True}
    assert dash["missing_viewports"] == ["tablet"]
    assert dash["captures"]["desktop"]["id"] == "dash-d-dup"
    assert dash["captures"]["mobile"]["id"] == "dash-m"
    assert settings["screen_id"] == "url:https://app.test/settings"
    assert settings["viewports"] == {"mobile": False, "tablet": False, "desktop": True}
    assert settings["missing_viewports"] == ["mobile", "tablet"]
    assert settings["captures"]["mobile"]["captured"] is False
    assert settings["captures"]["tablet"]["capture_status"] == "pending"
    assert report["missing_by_viewport"] == {
        "mobile": ["Settings"],
        "tablet": ["Dashboard", "Settings"],
        "desktop": [],
    }
    assert report["missing_screens_by_viewport"] == report["missing_by_viewport"]
    assert report["captured_by_viewport"] == {"mobile": 1, "tablet": 0, "desktop": 2}
    assert report["total_screens"] == 2
    assert report["total_viewports"] == 3
    assert report["total_cells"] == 6
    assert report["captured_cells"] == 3
    assert report["missing_cells"] == 3
    assert report["coverage_pct"] == 50.0
    assert report["complete"] is False
    assert report["missing_viewports"] == [
        {
            "screen": "Dashboard",
            "screen_id": "url:https://app.test/dashboard",
            "source_url": "https://app.test/dashboard",
            "missing_viewports": ["tablet"],
        },
        {
            "screen": "Settings",
            "screen_id": "url:https://app.test/settings",
            "source_url": "https://app.test/settings",
            "missing_viewports": ["mobile", "tablet"],
        },
    ]
    assert compute_viewport_coverage(captures, "admin") == report


def test_coverage_complete_empty_and_profile_extra_viewport():
    complete = compute_viewport_coverage(
        [
            _capture("m", website="complete-automate", viewport="mobile"),
            _capture("t", website="complete-automate", viewport="tablet"),
            _capture("d", website="complete-automate", viewport="desktop"),
        ],
        "complete-automate",
        profile_viewports={"completeautomate": []},
    )
    assert complete["profile"] == "completeautomate"
    assert complete["complete"] is True
    assert complete["coverage_pct"] == 100.0
    assert complete["missing_cells"] == 0
    assert complete["missing_by_viewport"] == {
        "mobile": [],
        "tablet": [],
        "desktop": [],
    }

    empty = compute_viewport_coverage([], "vimalmenon")
    assert empty["screens"] == []
    assert empty["total_cells"] == 0
    assert empty["coverage_pct"] == 0.0
    assert empty["complete"] is False
    assert empty["missing_by_viewport"] == {
        "mobile": [],
        "tablet": [],
        "desktop": [],
    }

    report = compute_viewport_coverage(
        [
            _capture("d", viewport="desktop"),
            _capture("w", viewport="wide", status="done"),
        ],
        "admin",
        profile_viewports={"admin": [{"name": "wide", "width": 1920, "height": 1080}]},
    )
    assert report["viewport_names"] == ["mobile", "tablet", "desktop", "wide"]
    assert report["screens"][0]["viewports"] == {
        "mobile": False,
        "tablet": False,
        "desktop": True,
        "wide": True,
    }
    assert report["missing_by_viewport"]["wide"] == []

    # Unknown website values are ignored; missing source_url falls back to scene.
    scene_only = compute_viewport_coverage(
        [
            _capture(
                "legacy",
                viewport="desktop",
                source_url="",
                scene="Legacy Screen",
            )
        ],
        "admin",
    )
    assert scene_only["screens"][0]["screen"] == "Legacy Screen"
    assert scene_only["screens"][0]["screen_id"] == "scene:legacy screen"
    assert scene_only["screens"][0]["source_url"] is None


def _stored(kwargs):
    sid = kwargs.get("screenshot_id") or "generated"
    return {
        "id": sid,
        "name": kwargs.get("name") or f"{sid}.png",
        "scene": kwargs.get("scene") or "",
        "website": kwargs.get("website") or "",
        "viewport": kwargs.get("viewport") or "",
        "scope": kwargs.get("scope") or "",
        "s3_key": None,
        "url": None,
        "source_url": kwargs.get("source_url"),
        "created_at": "2026-12-22T00:00:00Z",
        "capture_status": kwargs.get("capture_status"),
        "capture_error": kwargs.get("capture_error"),
        "capture_job": kwargs.get("capture_job"),
    }


def test_coverage_api_endpoints_and_deterministic(client, monkeypatch):
    captures = [
        _capture("dash-d", viewport="desktop"),
        _capture("dash-m", viewport="mobile"),
        _capture(
            "settings-d",
            viewport="desktop",
            source_url="https://app.test/settings",
            scene="Settings",
        ),
    ]
    monkeypatch.setattr(main, "list_screenshots", AsyncMock(return_value=captures))

    first = client.get("/profiles/admin/coverage")
    second = client.get("/coverage/admin")
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    body = first.json()
    assert body["profile"] == "admin"
    assert body["missing_by_viewport"]["tablet"] == ["Dashboard", "Settings"]
    assert [item["width"] for item in body["viewports"]] == [375, 768, 1440]
    main.list_screenshots.assert_awaited()

    matrix = client.get("/profiles/complete-automate/viewports")
    assert matrix.status_code == 200
    assert matrix.json() == {
        "profile": "completeautomate",
        "viewports": [
            {"name": "mobile", "width": 375, "height": 812},
            {"name": "tablet", "width": 768, "height": 1024},
            {"name": "desktop", "width": 1440, "height": 900},
        ],
        "viewport_names": ["mobile", "tablet", "desktop"],
    }


def test_matrix_capture_endpoint_creates_job_per_viewport(client, monkeypatch):
    saved = []

    async def save(**kwargs):
        record = _stored(kwargs)
        saved.append(record)
        return record

    created = AsyncMock()

    async def update(shot_id, fields):
        record = next(item for item in saved if item["id"] == shot_id)
        return {**record, **fields}

    monkeypatch.setattr(main, "save_screenshot", AsyncMock(side_effect=save))
    monkeypatch.setattr(main, "create_capture_job", created)
    monkeypatch.setattr(main, "update_screenshot", AsyncMock(side_effect=update))

    response = client.post(
        "/profiles/completeautomate/captures",
        json={
            "url": " https://completeautomate.com/ ",
            "scene": "Home",
            "scope": "screen",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["profile"] == "completeautomate"
    assert body["screen"] == "Home"
    assert body["source_url"] == "https://completeautomate.com/"
    assert [item["viewport"] for item in body["items"]] == [
        "mobile",
        "tablet",
        "desktop",
    ]
    assert len({item["id"] for item in body["items"]}) == 3
    assert [item["capture_status"] for item in body["items"]] == ["pending"] * 3
    assert [item["website"] for item in body["items"]] == ["complete-automate"] * 3
    assert created.await_count == 3
    calls = {call.args[0]: call.kwargs for call in created.await_args_list}
    assert {kwargs["viewport"] for kwargs in calls.values()} == {
        "mobile",
        "tablet",
        "desktop",
    }
    assert {
        (kwargs["viewport"], kwargs["viewport_width"], kwargs["viewport_height"])
        for kwargs in calls.values()
    } == {
        ("mobile", 375, 812),
        ("tablet", 768, 1024),
        ("desktop", 1440, 900),
    }
    assert all(kwargs["scene"] == "Home" for kwargs in calls.values())

    response = client.post(
        "/profiles/admin/screens/Settings/captures",
        json={"url": "https://admin.test/settings"},
    )
    assert response.status_code == 200
    assert response.json()["screen"] == "Settings"
    assert all(item["scene"] == "Settings" for item in response.json()["items"])
    assert response.json()["items"][0]["website"] == "admin"

    assert (
        client.post("/profiles/admin/captures", json={"url": "   "}).status_code == 400
    )


def test_matrix_capture_partial_job_failure_marks_only_that_capture(
    client, monkeypatch
):
    saved = []

    async def save(**kwargs):
        record = _stored(kwargs)
        saved.append(record)
        return record

    created = AsyncMock()

    async def create(shot_id, url, **kwargs):
        if kwargs["viewport"] == "tablet":
            raise RuntimeError("quota exceeded")

    created.side_effect = create

    async def update(shot_id, fields):
        record = next(item for item in saved if item["id"] == shot_id)
        return {**record, **fields}

    monkeypatch.setattr(main, "save_screenshot", AsyncMock(side_effect=save))
    monkeypatch.setattr(main, "create_capture_job", created)
    monkeypatch.setattr(main, "update_screenshot", AsyncMock(side_effect=update))

    response = client.post(
        "/profiles/vimalmenon/captures",
        json={"url": "https://vimalmenon.com", "scene": "Home"},
    )
    assert response.status_code == 200
    items = {item["viewport"]: item for item in response.json()["items"]}
    assert items["mobile"]["capture_status"] == "pending"
    assert items["tablet"]["capture_status"] == "failed"
    assert items["tablet"]["capture_error"] == "quota exceeded"
    assert items["desktop"]["capture_status"] == "pending"
    assert items["mobile"]["website"] == "vimal-menon"
