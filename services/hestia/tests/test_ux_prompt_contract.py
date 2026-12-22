"""COM-10227: UX Designer identity and prompt contract."""

import asyncio
from unittest.mock import AsyncMock, patch

import design_suggest
import designer_agent


def test_ux_agent_identity_is_consistent():
    assert design_suggest.UX_DESIGNER_NAME == "UX Designer"
    assert design_suggest.UX_DESIGNER_ID == "ux-designer"
    assert designer_agent.AUTHOR == "UX Designer"
    assert designer_agent.AGENT_NAME == "UX Designer"
    assert designer_agent.AGENT_ID == "ux-designer"


def test_ux_prompt_contract_states_boundary_and_sources_of_truth():
    contract = design_suggest.UX_PROMPT_CONTRACT
    assert "mobile" in contract and "tablet" in contract and "desktop" in contract
    assert "visual/experience decisions only" in contract.lower()
    assert "no code-level decisions" in contract.lower()
    assert "no story creation" in contract.lower()
    assert "no priority" in contract.lower()
    assert "Code Analyst" in contract
    assert "owns code-level calls" in contract
    assert "design wiki standards" in contract
    assert "design-standards" in contract
    assert "shared component library" in contract
    assert "apps/admin/src/components/ui/index.tsx" in contract
    assert designer_agent.UX_PROMPT_CONTRACT == contract


def test_generated_suggestion_prompt_includes_contract_standards_and_library():
    captured = []
    raw = '[{"title":"T","description":"D","severity":"high","component":"StoryRow","standard":"S"}]'
    with (
        patch(
            "design_suggest.get_article",
            new=AsyncMock(return_value={"content": "Design wiki standards body"}),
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
                side_effect=lambda data_url, prompt: captured.append(prompt) or raw
            ),
        ),
        patch(
            "design_suggest.inject_active_lessons",
            new=AsyncMock(side_effect=lambda agent, prompt, **kwargs: prompt),
        ),
    ):
        import httpx

        mc.return_value.__aenter__.return_value.get = AsyncMock(
            return_value=httpx.Response(
                200, content=b"bytes", request=httpx.Request("GET", "http://a/bytes")
            )
        )
        result = asyncio.run(design_suggest.generate_suggestions("x"))
    assert result["suggestions"]
    prompt = captured[0]
    assert design_suggest.UX_PROMPT_CONTRACT in prompt
    assert "Design wiki standards body" in prompt
    assert "Shared component library" in prompt
    assert "Code Analyst" in prompt
    assert "visual/experience decisions only" in prompt.lower()
