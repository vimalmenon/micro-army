"""COM-10109: active lessons in remaining Hestia prompt builders."""

import asyncio
import json
from copy import deepcopy
from unittest.mock import AsyncMock, patch

import agent_lessons as lessons_store
import blog_writer
import design_suggest
import scope_profiles
import script_writer
import site_suggestions
import ux_story_generator


def _documents(monkeypatch):
    docs = {}

    async def get_item(app, key):
        return deepcopy(docs.get((app, key)))

    async def put_item(app, key, **fields):
        docs[app, key] = deepcopy(fields)

    monkeypatch.setattr(lessons_store, "get_item", get_item)
    monkeypatch.setattr(lessons_store, "put_item", put_item)
    monkeypatch.setattr(
        scope_profiles,
        "get_active_profile_focus",
        AsyncMock(return_value={"profile": "admin", "exists": True}),
    )
    return docs


def _seed(agent_id, monkeypatch, label):
    asyncio.run(
        lessons_store.add_lesson(agent_id, f"{label} active lesson", evidence="e")
    )
    retired = asyncio.run(
        lessons_store.add_lesson(agent_id, f"{label} retired lesson", evidence="e")
    )
    asyncio.run(lessons_store.retire_lesson(agent_id, retired["id"]))


def test_blog_and_script_prompts_include_active_lessons(monkeypatch):
    _documents(monkeypatch)
    _seed("blog-writer", monkeypatch, "blog")
    _seed("script-writer", monkeypatch, "script")

    gen = AsyncMock(return_value="post")
    monkeypatch.setattr(blog_writer, "generate_text", gen)
    asyncio.run(blog_writer.generate_blog_post("topic", "description", [], []))
    system = gen.await_args.args[1]
    assert "blog active lesson" in system
    assert "blog retired lesson" not in system
    assert "advisory background only" in system

    gen = AsyncMock(return_value="script text")
    monkeypatch.setattr(script_writer, "generate_text", gen)
    asyncio.run(script_writer.generate_script_text("topic", [], [], []))
    system = gen.await_args.args[1]
    assert "script active lesson" in system
    assert "script retired lesson" not in system
    assert "advisory background only" in system


def test_ux_and_site_review_prompts_include_active_lessons(monkeypatch):
    _documents(monkeypatch)
    _seed("ux-designer", monkeypatch, "ux")
    _seed("site-suggestions:seo", monkeypatch, "seo")

    gen = AsyncMock(
        return_value='{"title": "UX: Improve nav", "description": "d", "priority": 3}'
    )
    monkeypatch.setattr(ux_story_generator, "generate_text", gen)
    asyncio.run(ux_story_generator.generate_ux_candidate("rec", "focus", []))
    system = gen.await_args.kwargs["system"]
    assert "ux active lesson" in system
    assert "ux retired lesson" not in system
    assert "advisory background only" in system

    gen = AsyncMock(return_value="[]")
    monkeypatch.setattr(site_suggestions, "generate_text", gen)
    asyncio.run(site_suggestions._run_agent("vimalmenon.com", "seo", []))
    system = gen.await_args.kwargs["system"]
    assert "seo active lesson" in system
    assert "seo retired lesson" not in system
    assert "advisory background only" in system


def test_design_suggestions_prompt_includes_active_lessons(monkeypatch):
    _documents(monkeypatch)
    _seed("ux-designer", monkeypatch, "design")
    captured = []
    raw_json = json.dumps(
        [{"title": "T", "description": "D", "severity": "high", "component": "", "standard": ""}]
    )
    with (
        patch(
            "design_suggest.get_article",
            new=AsyncMock(return_value={"content": "Design standards"}),
        ),
        patch(
            "design_suggest.get_screenshot",
            new=AsyncMock(
                return_value={
                    "id": "x",
                    "url": "http://a/bytes",
                    "website": "admin",
                    "scene": "s",
                    "viewport": "desktop",
                }
            ),
        ),
        patch("design_suggest.httpx.AsyncClient") as mc,
        patch(
            "design_suggest.analyze_image",
            new=AsyncMock(
                side_effect=lambda data_url, prompt: captured.append(prompt) or raw_json
            ),
        ),
    ):
        import httpx

        mc.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=httpx.Response(
                200, content=b"fakebytes", request=httpx.Request("GET", "http://a/bytes")
            )
        )
        result = asyncio.run(design_suggest.generate_suggestions("x"))
    assert result["suggestions"]
    prompt = captured[0]
    assert "design active lesson" in prompt
    assert "design retired lesson" not in prompt
    assert "advisory background only" in prompt
