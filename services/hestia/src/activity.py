"""Query frontend user-activity events stored in Loki."""

import json

from loki_client import query_log_entries


def _escape_logql_literal(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


async def query_activity(
    user: str | None,
    event_type: str | None,
    page: str | None,
    since_minutes: int,
    limit: int,
) -> dict:
    selector = '{app="helios"}'
    if event_type is not None:
        selector = f'{{app="helios", type="{_escape_logql_literal(event_type)}"}}'

    try:
        entries = await query_log_entries(selector, limit, since_minutes)
        events = []
        for entry in entries:
            try:
                event = json.loads(entry["line"])
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue

            event["ts"] = entry["ts"]
            event_user = event.get("user")
            if user is not None:
                user_text = (
                    " ".join(
                        str(event_user.get(field, ""))
                        for field in ("email", "username", "id")
                    )
                    if isinstance(event_user, dict)
                    else ""
                )
                if user.lower() not in user_text.lower():
                    continue
            if page is not None and page.lower() not in str(event.get("page", "")).lower():
                continue

            events.append(event)

        events.reverse()
        return {"events": events, "query": selector, "total": len(events)}
    except Exception:
        return {"events": [], "query": selector, "total": 0}
