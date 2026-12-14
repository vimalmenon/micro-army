import logging
from datetime import datetime, timezone
from uuid import uuid4

import clio_client

logger = logging.getLogger(__name__)


async def record_audit(
    job_name: str,
    action: str,
    actor: str,
    before: dict | None,
    after: dict | None,
) -> None:
    """Write a mutation audit record without affecting the caller."""
    record_id = uuid4().hex
    try:
        await clio_client.put_item(
            "horae-audit",
            record_id,
            job_name=job_name,
            action=action,
            actor=actor,
            before=before or {},
            after=after or {},
            created_at=datetime.now(timezone.utc).isoformat(),
        )
    except Exception as exc:
        logger.error("audit write failed: %s", exc)
