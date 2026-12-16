# Horae — Cron-Job Registry

Horae is named for the Horae (Ὧραι), the Greek goddesses of the
hours and seasons. Its domain is scheduled time.

Horae owns the Clio `app="cron-jobs"` registry for scheduled jobs.

S1 provides:
- Cron-job listing
- Individual job lookup
- Cron expression validation
- Timezone validation
- Target allowlist validation
- Protected job updates
- Enable/disable mutations
- Mutation audit records in Clio

Endpoints:
- `GET /health`
- `GET /api/v1/jobs`
- `POST /api/v1/cron/preview` and `GET /api/v1/jobs/preview` — describe a cron expression and return its next five fire times.
- `GET /api/v1/jobs/{name}`
- `PUT /api/v1/jobs/{name}`
- `PATCH /api/v1/jobs/{name}`
- `POST /api/v1/dispatch/{job}` — run a registered job, record `last_run_at`, `last_status`, and `last_duration_ms`, and report via its configured reporting medium.

## S2 — dispatch + reporting

- Dispatch resolves each job's allowlisted target: an HTTP URL or a fixed `service_command` key. It invokes targets over HTTP, never through a shell. Unknown or unwired targets are rejected with a 4xx response.
- Reporting mediums:
  - `telegram` — POST to Hermes `/send-html`
  - `none` — no report
  - `email` — POST to Iris `/email`, using `reporting_target` as the recipient
- Reporting is fail-soft.
- The seeded `classify_story_features` job is wired to Hestia's internal `POST /api/v1/internal/story-features/classify` endpoint for service-to-service calls using `X-API-Key`.

## Single source of truth

**DECISION:** The Kubernetes CronJob `schedule` is the authoritative time trigger. The registry `cron_expr` is a validated, human-readable mirror for display and validation only. Horae's `/api/v1/dispatch/{job}` endpoint runs whenever it is called and does not re-evaluate `cron_expr`.
