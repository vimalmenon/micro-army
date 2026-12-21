"""Admin API for story templates, version history, and usage."""

from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

import story_templates as store
from athena_client import UpstreamError
from auth.dependencies import require_admin

router = APIRouter(
    prefix="/api/v1/story-templates",
    tags=["story-templates"],
    dependencies=[Depends(require_admin)],
)


class StoryTemplateCreateRequest(BaseModel):
    id: str | None = None
    name: str
    description: str = ""
    content: str
    created_by: str = "admin"


class StoryTemplateUpdateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    content: str | None = None
    expected_version: int | None = None
    updated_by: str = "admin"


class StoryTemplateUseRequest(BaseModel):
    source: str = "generation"
    count: int = 1


class StoryTemplateFieldEditsRequest(BaseModel):
    fields: list[str]
    source: str = "edit"


@contextmanager
def _map_errors():
    try:
        yield
    except store.TemplateNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except store.TemplateVersionConflict as exc:
        raise HTTPException(
            409, {"message": str(exc), "expected": exc.expected, "actual": exc.actual}
        ) from exc
    except store.TemplateExistsError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except UpstreamError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.get("")
async def list_story_templates():
    with _map_errors():
        items = await store.list_templates()
        return {"items": items, "total": len(items)}


@router.post("")
async def create_story_template(body: StoryTemplateCreateRequest):
    with _map_errors():
        return await store.create_template(
            body.id,
            name=body.name,
            content=body.content,
            description=body.description,
            created_by=body.created_by,
        )


@router.get("/analytics")
async def story_template_analytics():
    with _map_errors():
        return await store.get_template_analytics()


@router.get("/{template_id}/analytics")
async def template_analytics(template_id: str):
    with _map_errors():
        return await store.get_template_analytics(template_id)


@router.get("/{template_id}")
async def get_story_template(template_id: str):
    with _map_errors():
        template = await store.get_template(template_id)
        if template is None:
            raise store.TemplateNotFoundError(f"Template {template_id!r} not found")
        return template


@router.put("/{template_id}")
async def update_story_template(template_id: str, body: StoryTemplateUpdateRequest):
    with _map_errors():
        return await store.update_template(template_id, **body.model_dump())


@router.get("/{template_id}/versions")
async def template_versions(template_id: str):
    with _map_errors():
        return await store.list_template_versions(template_id)


@router.get("/{template_id}/versions/{version}")
async def template_version(template_id: str, version: int):
    with _map_errors():
        snapshot = await store.get_template_version(template_id, version)
        if snapshot is None:
            raise store.TemplateNotFoundError(
                f"Template {template_id!r} version {version} not found"
            )
        return snapshot


@router.post("/{template_id}/usage")
async def record_template_usage(
    template_id: str, body: StoryTemplateUseRequest | None = None
):
    with _map_errors():
        return await store.record_template_use(
            template_id, **(body or StoryTemplateUseRequest()).model_dump()
        )


@router.post("/{template_id}/edits")
async def record_template_edits(template_id: str, body: StoryTemplateFieldEditsRequest):
    with _map_errors():
        return await store.record_template_field_edits(template_id, **body.model_dump())
