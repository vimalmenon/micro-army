"""Deterministic viewport coverage computation from stored Argus captures."""

from viewports import expand_viewport_matrix, normalize_profile


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _normalize_url(url: object) -> str:
    text = _text(url)
    if not text:
        return ""
    return text.rstrip("/") or text


def _screen_identity(item: dict) -> tuple[str, str, str, str]:
    source_url = _normalize_url(item.get("source_url"))
    scene = _text(item.get("scene"))
    name = _text(item.get("name"))
    capture_id = _text(item.get("id"))
    if source_url:
        screen_id = f"url:{source_url}"
    elif scene:
        screen_id = f"scene:{scene.casefold()}"
    else:
        screen_id = f"capture:{capture_id or name}"
    label = scene or source_url or name or capture_id
    return screen_id, label, scene, source_url


def _is_captured(item: dict) -> bool:
    status = _text(item.get("capture_status")).casefold()
    return status not in {"pending", "running", "failed"}


def _capture_summary(item: dict, viewport: str) -> dict:
    return {
        "screenshot_id": _text(item.get("id")),
        "id": _text(item.get("id")),
        "viewport": viewport,
        "captured": _is_captured(item),
        "capture_status": item.get("capture_status"),
        "url": item.get("url"),
        "source_url": item.get("source_url"),
        "name": _text(item.get("name")),
        "created_at": _text(item.get("created_at")),
    }


def _latest(items: list[dict]) -> dict:
    return max(
        items,
        key=lambda item: (_text(item.get("created_at")), _text(item.get("id"))),
    )


def compute_viewport_coverage(
    captures: list[dict],
    profile: object,
    *,
    profile_viewports: object = None,
) -> dict:
    """Compute screens x viewports coverage for one profile from stored captures."""
    canonical = normalize_profile(profile)
    viewports = expand_viewport_matrix(canonical, overrides=profile_viewports)
    viewport_names = [item["name"] for item in viewports]
    cells: dict[str, dict[str, list[dict]]] = {}
    identities: dict[str, tuple[str, str, str]] = {}
    for capture in captures if isinstance(captures, list) else []:
        if not isinstance(capture, dict):
            continue
        if (
            normalize_profile(capture.get("website") or capture.get("profile"))
            != canonical
        ):
            continue
        viewport = _text(capture.get("viewport")).casefold()
        if viewport not in viewport_names:
            continue
        screen_id, label, scene, source_url = _screen_identity(capture)
        identities[screen_id] = (label, scene, source_url)
        cells.setdefault(screen_id, {}).setdefault(viewport, []).append(capture)

    screens = []
    missing_by_viewport: dict[str, list[str]] = {name: [] for name in viewport_names}
    captured_by_viewport: dict[str, int] = {name: 0 for name in viewport_names}
    screen_missing: list[dict] = []
    captured_cells = 0
    for screen_id in sorted(cells):
        label, scene, source_url = identities[screen_id]
        viewport_cells = cells[screen_id]
        row: dict[str, bool] = {}
        capture_details: dict[str, dict] = {}
        row_missing: list[str] = []
        for viewport in viewport_names:
            records = viewport_cells.get(viewport, [])
            captured_records = [item for item in records if _is_captured(item)]
            if captured_records:
                chosen = _latest(captured_records)
                row[viewport] = True
                captured_cells += 1
                captured_by_viewport[viewport] += 1
            else:
                chosen = _latest(records) if records else None
                row[viewport] = False
                row_missing.append(viewport)
                missing_by_viewport[viewport].append(label)
            if chosen is not None:
                capture_details[viewport] = _capture_summary(chosen, viewport)
        screens.append(
            {
                "screen": label,
                "screen_id": screen_id,
                "scene": scene,
                "source_url": source_url or None,
                "viewports": row,
                "missing_viewports": row_missing,
                "captures": capture_details,
            }
        )
        if row_missing:
            screen_missing.append(
                {
                    "screen": label,
                    "screen_id": screen_id,
                    "source_url": source_url or None,
                    "missing_viewports": row_missing,
                }
            )
    for viewport in missing_by_viewport:
        missing_by_viewport[viewport] = sorted(set(missing_by_viewport[viewport]))
    total_screens = len(screens)
    total_viewports = len(viewport_names)
    total_cells = total_screens * total_viewports
    missing_cells = total_cells - captured_cells
    coverage_pct = (
        round((captured_cells / total_cells) * 100, 1) if total_cells else 0.0
    )
    return {
        "profile": canonical,
        "viewports": viewports,
        "viewport_names": viewport_names,
        "screens": screens,
        "total_screens": total_screens,
        "total_viewports": total_viewports,
        "total_cells": total_cells,
        "captured_cells": captured_cells,
        "missing_cells": missing_cells,
        "coverage_pct": coverage_pct,
        "missing_by_viewport": missing_by_viewport,
        "missing_screens_by_viewport": missing_by_viewport,
        "captured_by_viewport": captured_by_viewport,
        "missing_viewports": screen_missing,
        "complete": total_cells > 0 and missing_cells == 0,
    }
