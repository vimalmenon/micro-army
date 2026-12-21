"""Versioned story templates and per-template usage stored in Clio."""

import re
from datetime import datetime, timezone

import httpx

from athena_client import UpstreamError
from clio_client import get_item_strict as get_item  # Outages are not missing items.
from clio_client import put_item, query_items

TEMPLATE_APP = "story-templates"
USAGE_APP = "story-template-usage"
DEFAULT_TEMPLATE_ID = "default"
DEFAULT_TEMPLATE_NAME = "Product management story template"
DEFAULT_TEMPLATE_DESCRIPTION = (
    "Canonical story structure used by AI product-owner generation."
)
DEFAULT_TEMPLATE_CONTENT = """## 1. Context
- Describe the problem and why it matters.

## 2. Acceptance Criteria
- State an observable outcome.

## 3. Test Plan
- Describe how to verify the outcome.

## 4. Definition of Done
- List what must be complete before closing the story.

## 5. Dependencies
- List dependencies or state that there are none."""

_TEMPLATE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


class TemplateNotFoundError(LookupError):
    pass


class TemplateExistsError(ValueError):
    pass


class TemplateVersionConflict(ValueError):
    def __init__(self, expected: int, actual: int):
        self.expected = expected
        self.actual = actual
        super().__init__(f"Expected template version {expected}, found {actual}")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _version_id(template_id: str, version: int) -> str:
    return f"{template_id}@v{version}"


def slugify_template_id(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "template"


def _integer(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _text(value, default: str = "") -> str:
    return value if isinstance(value, str) else default


def _timestamp(value) -> str | None:
    return _text(value) or None


def _snapshot(template_id: str, item: dict) -> dict:
    version = max(1, _integer(item.get("version")))
    return {
        "version": version,
        "version_id": _text(item.get("version_id"))
        or _version_id(template_id, version),
        "name": _text(item.get("name")),
        "description": _text(item.get("description")),
        "content": _text(item.get("content")),
        "created_at": _timestamp(item.get("created_at")),
        "updated_at": _timestamp(item.get("updated_at")),
    }


def _coerce_template(template_id: str, item: dict) -> dict:
    current = _snapshot(template_id, item)
    history = item.get("history")
    snapshots = [
        _snapshot(template_id, entry)
        for entry in (history if isinstance(history, list) else [])
        if isinstance(entry, dict)
        and 0 < _integer(entry.get("version")) < current["version"]
    ]
    return {
        "id": template_id,
        **current,
        "history": sorted(snapshots, key=lambda entry: entry["version"]),
        "created_by": _text(item.get("created_by")),
    }


def _default_template() -> dict:
    return _coerce_template(
        DEFAULT_TEMPLATE_ID,
        {
            "name": DEFAULT_TEMPLATE_NAME,
            "description": DEFAULT_TEMPLATE_DESCRIPTION,
            "content": DEFAULT_TEMPLATE_CONTENT,
            "created_by": "system",
        },
    )


async def get_template(template_id: str) -> dict | None:
    item = await get_item(TEMPLATE_APP, template_id)
    if item is None:
        return _default_template() if template_id == DEFAULT_TEMPLATE_ID else None
    return _coerce_template(template_id, item)


async def _require_template(template_id: str) -> dict:
    template = await get_template(template_id)
    if template is None:
        raise TemplateNotFoundError(f"Template {template_id!r} not found")
    return template


def _indexed_items(items: list[dict]) -> dict[str, dict]:
    return {
        item["id"]: item
        for item in items
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
    }


async def list_templates() -> list[dict]:
    items = _indexed_items(await query_items(TEMPLATE_APP, strict=True))
    items.setdefault(DEFAULT_TEMPLATE_ID, _default_template())
    return [
        _coerce_template(template_id, items[template_id])
        for template_id in sorted(items)
    ]


def _required_text(field: str, value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError(f"{field} must not be blank")
    return value


async def _persist(app: str, record: dict) -> dict:
    fields = {key: value for key, value in record.items() if key != "id"}
    try:
        saved = await put_item(app, record["id"], **fields)
    except (httpx.HTTPError, ValueError) as exc:
        raise UpstreamError(f"Clio write to {app} failed: {exc}") from exc
    return saved if isinstance(saved, dict) else record


async def create_template(
    template_id: str | None = None,
    *,
    name: str,
    content: str,
    description: str = "",
    created_by: str = "admin",
) -> dict:
    name = _required_text("name", name)
    content = _required_text("content", content)
    if template_id is None:
        template_id = slugify_template_id(name)
    if not _TEMPLATE_ID.fullmatch(template_id):
        raise ValueError("invalid template id")
    if await get_template(template_id) is not None:
        raise TemplateExistsError(f"Template {template_id!r} already exists")
    now = _now()
    record = {
        "id": template_id,
        "name": name,
        "description": description,
        "content": content,
        "version": 1,
        "version_id": _version_id(template_id, 1),
        "history": [],
        "created_at": now,
        "updated_at": now,
        "created_by": created_by,
    }
    return _coerce_template(template_id, await _persist(TEMPLATE_APP, record))


async def update_template(
    template_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
    content: str | None = None,
    expected_version: int | None = None,
    updated_by: str = "admin",
) -> dict:
    current = await _require_template(template_id)
    if expected_version is not None and int(expected_version) != current["version"]:
        raise TemplateVersionConflict(int(expected_version), current["version"])
    if name is None and description is None and content is None:
        raise ValueError("no fields to update")

    version = current["version"] + 1
    record = {
        **current,
        "name": current["name"] if name is None else _required_text("name", name),
        "description": current["description"] if description is None else description,
        "content": (
            current["content"]
            if content is None
            else _required_text("content", content)
        ),
        "version": version,
        "version_id": _version_id(template_id, version),
        "history": [*current["history"], _snapshot(template_id, current)],
        "updated_at": _now(),
    }
    return _coerce_template(template_id, await _persist(TEMPLATE_APP, record))


async def list_template_versions(template_id: str) -> dict:
    current = await _require_template(template_id)
    return {
        "template_id": template_id,
        "current_version": current["version"],
        "current_version_id": current["version_id"],
        "items": [
            {**_snapshot(template_id, current), "is_current": True},
            *({**entry, "is_current": False} for entry in reversed(current["history"])),
        ],
    }


async def get_template_version(template_id: str, version: int) -> dict | None:
    if type(version) is not int:
        return None
    current = await get_template(template_id)
    if current is None:
        return None
    if version == current["version"]:
        return {**_snapshot(template_id, current), "is_current": True}
    for entry in current["history"]:
        if version == entry["version"]:
            return {**entry, "is_current": False}
    return None


def _coerce_usage(template_id: str, item: dict) -> dict:
    counts = item.get("field_edit_counts")
    counts = counts if isinstance(counts, dict) else {}
    return {
        "id": template_id,
        "uses": max(0, _integer(item.get("uses"))),
        "field_edit_counts": {
            field: max(0, _integer(count))
            for field, count in counts.items()
            if isinstance(field, str) and field
        },
        "total_field_edits": max(0, _integer(item.get("total_field_edits"))),
        "last_used_at": _timestamp(item.get("last_used_at")),
        "last_edited_at": _timestamp(item.get("last_edited_at")),
        "updated_at": _timestamp(item.get("updated_at")),
    }


async def get_template_usage(template_id: str) -> dict:
    return _coerce_usage(template_id, await get_item(USAGE_APP, template_id) or {})


async def record_template_use(
    template_id: str, *, source: str = "generation", count: int = 1
) -> dict:
    await _require_template(template_id)
    if type(count) is not int or count < 1:
        raise ValueError("count must be an integer greater than zero")
    usage = await get_template_usage(template_id)
    now = _now()
    usage.update(uses=usage["uses"] + count, last_used_at=now, updated_at=now)
    return _coerce_usage(template_id, await _persist(USAGE_APP, usage))


async def record_template_field_edits(
    template_id: str, fields: list[str], *, source: str = "edit"
) -> dict:
    await _require_template(template_id)
    unique = dict.fromkeys(
        re.sub(r"[\s-]+", "_", field.strip().lower())
        for field in fields
        if field.strip()
    )
    if not unique:
        raise ValueError("fields are required")
    usage = await get_template_usage(template_id)
    counts = usage["field_edit_counts"]
    for field in unique:
        counts[field] = counts.get(field, 0) + 1
    now = _now()
    usage.update(
        total_field_edits=usage["total_field_edits"] + len(unique),
        last_edited_at=now,
        updated_at=now,
    )
    return _coerce_usage(template_id, await _persist(USAGE_APP, usage))


def _analytics_entry(template: dict, usage: dict) -> dict:
    counts = usage["field_edit_counts"]
    return {
        "id": template["id"],
        "name": template["name"],
        "description": template.get("description", ""),
        "version": template["version"],
        "version_id": template["version_id"],
        "uses": usage["uses"],
        "field_edit_counts": counts,
        "total_field_edits": usage["total_field_edits"],
        "most_edited_fields": [
            {"field": field, "count": count}
            for field, count in sorted(
                counts.items(), key=lambda pair: (-pair[1], pair[0])
            )
        ],
        "last_used_at": usage["last_used_at"],
        "last_edited_at": usage["last_edited_at"],
    }


async def get_template_analytics(template_id: str | None = None) -> dict:
    if template_id is not None:
        template = await _require_template(template_id)
        return _analytics_entry(template, await get_template_usage(template_id))

    templates = await list_templates()
    usage = _indexed_items(await query_items(USAGE_APP, strict=True))
    entries = [
        _analytics_entry(
            template, _coerce_usage(template["id"], usage.get(template["id"], {}))
        )
        for template in templates
    ]
    return {
        "items": entries,
        "total": len(entries),
        "totals": {
            "templates": len(entries),
            "uses": sum(entry["uses"] for entry in entries),
            "total_field_edits": sum(entry["total_field_edits"] for entry in entries),
        },
        "generated_at": _now(),
    }
