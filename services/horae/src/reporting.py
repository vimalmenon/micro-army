"""Report Horae dispatch results through configured notification services."""

import html
import logging

import httpx
from config import settings

logger = logging.getLogger(__name__)


class Reporter:
    """Base interface for dispatch result reporters."""

    async def send(self, job_name: str, result: dict) -> str:
        raise NotImplementedError


class TelegramReporter(Reporter):
    """Send an HTML report through Hermes."""

    async def send(self, job_name: str, result: dict) -> str:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(
                    f"{settings.hermes_svc_url.rstrip('/')}/send-html",
                    json={"text": format_report(job_name, result)},
                )
            return "sent" if 200 <= response.status_code < 300 else "failed"
        except Exception as exc:
            logger.warning("telegram report failed: %s", exc)
            return "failed"


class NoneReporter(Reporter):
    """Discard reports when reporting is disabled."""

    async def send(self, job_name: str, result: dict) -> str:
        return "none"


class EmailReporter(Reporter):
    """Send an HTML report through Iris."""

    def __init__(self, recipient: str | None) -> None:
        self.recipient = recipient

    async def send(self, job_name: str, result: dict) -> str:
        if not self.recipient:
            return "no-recipient"

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(
                    f"{settings.iris_svc_url.rstrip('/')}/email",
                    json={
                        "to": self.recipient,
                        "subject": f"Horae: {job_name} {result.get('status')}",
                        "body": format_report(job_name, result),
                        "body_type": "html",
                    },
                )
            return "sent" if 200 <= response.status_code < 300 else "failed"
        except Exception as exc:
            logger.warning("email report failed: %s", exc)
            return "failed"


def build_reporter(medium: str, target: str | None) -> Reporter:
    """Build the reporter selected by a job configuration."""
    if medium == "telegram":
        return TelegramReporter()
    if medium == "none":
        return NoneReporter()
    if medium == "email":
        return EmailReporter(target)
    raise ValueError(f"unknown reporting medium: {medium}")


def format_report(job_name: str, result: dict) -> str:
    """Format a dispatch result as Telegram-compatible HTML."""
    status = str(result.get("status", ""))
    icon = "✅" if status == "success" else "⚠️"
    lines = [
        f"🕐 <b>Horae dispatch: {html.escape(job_name)}</b>",
        f"{icon} Status: {html.escape(status)}",
        f"Duration: {html.escape(str(result.get('duration_ms', '')))}ms",
    ]

    body = result.get("body")
    if status == "success" and isinstance(body, dict):
        for key, value in body.items():
            escaped_key = html.escape(str(key))
            if isinstance(value, dict):
                lines.append(f"<b>{escaped_key}:</b>")
                lines.extend(
                    f"• {html.escape(str(subkey))}: " f"{html.escape(str(subvalue))}"
                    for subkey, subvalue in value.items()
                )
            else:
                lines.append(f"<b>{escaped_key}:</b> {html.escape(str(value))}")

    if result.get("error"):
        lines.append(f"<b>Error:</b> {html.escape(str(result['error']))}")

    return "\n".join(lines)


async def report(job_name: str, medium: str, target: str | None, result: dict) -> str:
    """Send a dispatch report without allowing reporter failures to escape."""
    try:
        reporter = build_reporter(medium, target)
    except ValueError:
        return "failed"
    return await reporter.send(job_name, result)
