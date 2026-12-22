"""COM-10229: profile-scoped design reviews, standards and screenshots."""

import asyncio
from unittest.mock import AsyncMock, patch

import design_profiles
import design_review_store
import design_suggest
import designer_agent
import httpx
import pytest


def test_profile_mapping_and_standards_lookup_per_profile():
    assert design_profiles.profile_for_website("admin") == "admin"
    assert design_profiles.profile_for_website("admin.completeautomate.com") == "admin"
    assert (
        design_profiles.profile_for_website("https://vimalmenon.com/work")
        == "vimalmenon"
    )
    assert (
        design_profiles.profile_for_website("home.completeautomate.com")
        == "completeautomate"
    )
    assert design_profiles.profile_for_website("completeautomate") == "completeautomate"
    assert design_profiles.profile_for_website("example.org") == ""
    assert (
        design_profiles.profile_for_screenshot({"website": "vimalmenon"})
        == "vimalmenon"
    )
    assert (
        design_profiles.profile_for_screenshot(
            {"url": "https://admin.completeautomate.com/x"}
        )
        == "admin"
    )
    assert (
        design_profiles.profile_for_screenshot({"labels": ["profile:completeautomate"]})
        == "completeautomate"
    )
    assert design_profiles.profile_for_screenshot({"profile": "admin"}) == "admin"
    assert design_profiles.profile_for_screenshot({}) == ""

    articles = {
        profile: design_profiles.standards_article_for_profile(profile)
        for profile in ("admin", "completeautomate", "vimalmenon")
    }
    assert len(set(articles.values())) == 3
    assert articles["admin"] == "design-standards"
    libraries = {
        profile: design_profiles.component_library_for_profile(profile)
        for profile in ("admin", "completeautomate", "vimalmenon")
    }
    assert len(set(libraries.values())) == 3
    assert "StoryRow" in libraries["admin"]
    assert "StoryRow" not in libraries["vimalmenon"]
    assert "Hero" in libraries["completeautomate"]


def _mock_image():
    return httpx.Response(
        200, content=b"bytes", request=httpx.Request("GET", "http://a/bytes")
    )


@pytest.mark.parametrize(
    ("profile", "website", "article", "standards", "other_standards"),
    [
        (
            "admin",
            "admin",
            "design-standards",
            "ADMIN STANDARDS BODY",
            "VIMAL STANDARDS BODY",
        ),
        (
            "completeautomate",
            "home.completeautomate.com",
            "design-standards-completeautomate",
            "MARKETING STANDARDS BODY",
            "ADMIN STANDARDS BODY",
        ),
        (
            "vimalmenon",
            "vimalmenon.com",
            "design-standards-vimalmenon",
            "VIMAL STANDARDS BODY",
            "ADMIN STANDARDS BODY",
        ),
    ],
)
def test_generate_suggestions_uses_only_the_screenshots_profile_standards(
    profile, website, article, standards, other_standards
):
    captured = []
    articles = {
        "design-standards": {"content": "ADMIN STANDARDS BODY"},
        "design-standards-completeautomate": {"content": "MARKETING STANDARDS BODY"},
        "design-standards-vimalmenon": {"content": "VIMAL STANDARDS BODY"},
    }
    get_article = AsyncMock(side_effect=lambda name: articles[name])
    raw = '[{"title":"T","description":"D","severity":"high","component":"Card","standard":"S"}]'
    with (
        patch("design_suggest.get_article", new=get_article),
        patch(
            "design_suggest.get_screenshot",
            new=AsyncMock(
                return_value={"id": "x", "url": "http://a/bytes", "website": website}
            ),
        ),
        patch("design_suggest.httpx.AsyncClient") as mc,
        patch(
            "design_suggest.analyze_image",
            new=AsyncMock(
                side_effect=lambda data, prompt: captured.append(prompt) or raw
            ),
        ),
        patch(
            "design_suggest.inject_active_lessons",
            new=AsyncMock(side_effect=lambda agent, prompt, **kwargs: prompt),
        ),
    ):
        mc.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=_mock_image()
        )
        result = asyncio.run(design_suggest.generate_suggestions("x"))
    assert result["profile"] == profile
    assert result["standards_article"] == article
    get_article.assert_awaited_once_with(article)
    prompt = captured[0]
    assert standards in prompt
    assert other_standards not in prompt
    assert f"for profile {profile}" in prompt


def test_review_records_profile_and_list_filters_by_profile():
    stored = []

    async def put(item):
        stored.append(item)
        return item

    with patch("design_review_store._put", new=put):
        admin = asyncio.run(
            design_review_store.create_review("Admin review", profile="admin")
        )
        vimal = asyncio.run(
            design_review_store.create_review("Vimal review", profile="vimalmenon")
        )
    assert admin["profile"] == "admin"
    assert vimal["profile"] == "vimalmenon"

    async def scan_post(url, json=None, headers=None):
        return (
            design_review_store.httpx.Response
            if False
            else type(
                "_R",
                (),
                {
                    "status_code": 200,
                    "json": lambda self: {"items": stored},
                    "text": "",
                },
            )()
        )

    with patch("design_review_store.httpx.AsyncClient") as cls:
        cls.return_value.__aenter__.return_value.post = AsyncMock(side_effect=scan_post)
        only_admin = asyncio.run(design_review_store.list_reviews(profile="admin"))
        only_vimal = asyncio.run(design_review_store.list_reviews(profile="vimalmenon"))
        all_items = asyncio.run(design_review_store.list_reviews())
    assert [item["id"] for item in only_admin] == [admin["id"]]
    assert [item["id"] for item in only_vimal] == [vimal["id"]]
    assert {item["id"] for item in all_items} == {admin["id"], vimal["id"]}
    with pytest.raises(ValueError):
        asyncio.run(design_review_store.create_review("Bad", profile="ghost"))


def test_designer_review_per_profile_isolation_and_history():
    admin_shot = {
        "id": "s-admin",
        "scene": "Admin",
        "website": "admin",
        "created_at": "2026-01-02T00:00:00Z",
    }
    vimal_shot = {
        "id": "s-vimal",
        "scene": "Portfolio",
        "website": "vimalmenon.com",
        "created_at": "2026-01-03T00:00:00Z",
    }
    vimal_existing = {
        "id": "r-vimal",
        "profile": "vimalmenon",
        "target": "screenshot:s-vimal",
        "version": 1,
        "updated_at": "2026-01-04T00:00:00Z",
    }
    list_reviews = AsyncMock(
        side_effect=lambda profile=None: (
            [vimal_existing] if profile == "vimalmenon" else []
        )
    )
    generate = AsyncMock(
        return_value={"suggestions": [], "standards_article": "design-standards-admin"}
    )
    create = AsyncMock(
        side_effect=lambda *args, **kwargs: {"id": "r-new", "version": 1}
    )
    with (
        patch("designer_agent.list_reviews", new=list_reviews),
        patch(
            "designer_agent.list_screenshots",
            new=AsyncMock(return_value=[admin_shot, vimal_shot]),
        ),
        patch("designer_agent.generate_suggestions", new=generate),
        patch("designer_agent.create_review", new=create),
    ):
        result = asyncio.run(designer_agent.run_designer_review(profile="admin"))
    list_reviews.assert_awaited_once_with(profile="admin")
    assert result["created"] == 1
    assert create.await_args.kwargs["profile"] == "admin"
    assert create.await_args.kwargs["target"] == "screenshot:s-admin"
    generate.assert_awaited_once_with("s-admin", profile="admin")

    # A review for profile A is never matched to profile B's screenshot history.
    assert (
        designer_agent.find_review_for_screenshot(
            [vimal_existing], "s-vimal", profile="admin"
        )
        is None
    )
    assert (
        designer_agent.find_review_for_screenshot(
            [vimal_existing], "s-vimal", profile="vimalmenon"
        )
        == vimal_existing
    )

    create.reset_mock()
    generate.reset_mock()
    with (
        patch(
            "designer_agent.list_reviews", new=AsyncMock(return_value=[vimal_existing])
        ),
        patch(
            "designer_agent.list_screenshots", new=AsyncMock(return_value=[vimal_shot])
        ),
        patch("designer_agent.generate_suggestions", new=generate) as nested_generate,
        patch("designer_agent.update_review", new=AsyncMock()) as update,
    ):
        result = asyncio.run(designer_agent.run_designer_review(profile="vimalmenon"))
    assert result["skipped"] == 1
    nested_generate.assert_not_awaited()
    update.assert_not_awaited()


def test_review_screenshot_ignores_other_profile_existing_review():
    shot = {
        "id": "s1",
        "scene": "Portfolio",
        "website": "vimalmenon.com",
        "created_at": "2026-01-02T00:00:00Z",
    }
    other_profile_review = {
        "id": "r-admin",
        "profile": "admin",
        "target": "screenshot:s1",
        "version": 1,
        "updated_at": "2026-01-03T00:00:00Z",
    }
    with (
        patch(
            "designer_agent.generate_suggestions",
            new=AsyncMock(return_value={"suggestions": []}),
        ) as generate,
        patch(
            "designer_agent.create_review",
            new=AsyncMock(return_value={"id": "r-new", "version": 1}),
        ) as create,
        patch("designer_agent.update_review", new=AsyncMock()) as update,
    ):
        result = asyncio.run(
            designer_agent.review_screenshot(shot, existing=other_profile_review)
        )
    assert result["action"] == "created"
    generate.assert_awaited_once_with("s1", profile="vimalmenon")
    create.assert_awaited_once()
    assert create.await_args.kwargs["profile"] == "vimalmenon"
    update.assert_not_awaited()
