"""Prometheus metrics for Hestia agent self-improvement."""

from prometheus_client import Counter, Gauge

AGENT_ACCEPTANCE_RATE = Gauge(
    "hestia_agent_acceptance_rate",
    "Acceptance rate of agent feedback verdicts over recent outcomes (0..1)",
    ["agent_id"],
)
AGENT_OUTCOMES_TOTAL = Counter(
    "hestia_agent_outcomes_total",
    "Agent outcome log entries recorded, by agent and signal",
    ["agent_id", "signal"],
)
AGENT_LESSON_COUNT = Gauge(
    "hestia_agent_lesson_count",
    "Agent lessons stored, by agent and status",
    ["agent_id", "status"],
)
AGENT_LESSON_SET_SIZE = Gauge(
    "hestia_agent_lesson_set_size",
    "Total lessons in the agent lesson set (active + retired)",
    ["agent_id"],
)
AGENT_LESSON_SET_CAP = Gauge(
    "hestia_agent_lesson_set_cap",
    "Configured maximum active lessons per agent",
    ["agent_id"],
)
AGENT_DIGEST_SUCCESS = Gauge(
    "hestia_agent_digest_success",
    "1 when the last agent lessons digest run succeeded, else 0",
    ["agent_id"],
)
AGENT_DIGEST_LAST_SUCCESS_TIMESTAMP = Gauge(
    "hestia_agent_digest_last_success_timestamp_seconds",
    "Unix timestamp of the last successful agent lessons digest run",
    ["agent_id"],
)
AGENT_DIGEST_RUNS = Counter(
    "hestia_agent_digest_runs_total",
    "Agent lessons digest runs, by agent and status",
    ["agent_id", "status"],
)


def observe_outcome(agent_id: str, signal: str) -> None:
    """Increment the outcome counter for a newly stored agent outcome."""
    key = (agent_id or "").strip()
    name = (signal or "").strip()
    if key and name:
        AGENT_OUTCOMES_TOTAL.labels(agent_id=key, signal=name).inc()


def observe_digest_run(
    agent_id: str, status: str, *, success_timestamp: float | None = None
) -> None:
    """Update digest run/success metrics for one agent (or the job key)."""
    key = (agent_id or "").strip()
    run_status = (status or "").strip().lower()
    if not key or not run_status:
        return
    AGENT_DIGEST_RUNS.labels(agent_id=key, status=run_status).inc()
    succeeded = 1 if run_status == "success" else 0
    AGENT_DIGEST_SUCCESS.labels(agent_id=key).set(succeeded)
    if succeeded and success_timestamp is not None:
        AGENT_DIGEST_LAST_SUCCESS_TIMESTAMP.labels(agent_id=key).set(success_timestamp)


def observe_agent_state(
    agent_id: str,
    *,
    acceptance_rate: float | None,
    active_lessons: int,
    retired_lessons: int,
    lesson_cap: int,
    last_success_timestamp: float | None,
    digest_success: bool,
) -> None:
    """Publish summary gauges for one agent."""
    key = (agent_id or "").strip()
    if not key:
        return
    AGENT_ACCEPTANCE_RATE.labels(agent_id=key).set(
        float(acceptance_rate) if acceptance_rate is not None else 0.0
    )
    AGENT_LESSON_COUNT.labels(agent_id=key, status="active").set(active_lessons)
    AGENT_LESSON_COUNT.labels(agent_id=key, status="retired").set(retired_lessons)
    AGENT_LESSON_SET_SIZE.labels(agent_id=key).set(active_lessons + retired_lessons)
    AGENT_LESSON_SET_CAP.labels(agent_id=key).set(lesson_cap)
    AGENT_DIGEST_SUCCESS.labels(agent_id=key).set(1 if digest_success else 0)
    if last_success_timestamp is not None:
        AGENT_DIGEST_LAST_SUCCESS_TIMESTAMP.labels(agent_id=key).set(
            last_success_timestamp
        )
    else:
        AGENT_DIGEST_LAST_SUCCESS_TIMESTAMP.labels(agent_id=key).set(0.0)
