"""Explain an anomaly: probable cause (LLM) + deep-links to Grafana/Loki."""

from urllib.parse import quote

from agent_lessons import inject_lessons
from config import settings
from pythia_client import generate_text

ANOMALY_AGENT_ID = "anomaly-explainer"


def grafana_explore_url(promql: str) -> str:
    expr = quote(f'{{"datasource":"Prometheus","expr":"{promql}"}}')
    return f"{settings.grafana_svc_url.rstrip('/')}/explore?orgId=1&left={expr}"


def loki_explore_url(logql: str) -> str:
    expr = quote(f'{{"datasource":"Loki","expr":"{logql}"}}')
    return f"{settings.grafana_svc_url.rstrip('/')}/explore?orgId=1&left={expr}"


async def explain(
    service: str, metric: str, value: str, baseline: str, log_lines: list[str]
) -> str:
    """Ask Pythia for a one-paragraph probable cause, grounded in the metric + logs."""
    prompt = (
        f"Service '{service}' shows an anomaly in {metric}: current {value} vs baseline {baseline}.\n"
        f"Recent logs for that service:\n"
        + ("\n".join(log_lines[:20]) or "(no logs)")
        + "\n\nGive a one-paragraph probable cause in plain English. "
        "Do not invent specifics that are not in the data."
    )
    system = await inject_lessons(
        ANOMALY_AGENT_ID, "You are a homelab SRE diagnosing a metric anomaly."
    )
    return await generate_text(prompt, system=system)
