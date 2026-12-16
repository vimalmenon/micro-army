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

**DECISION:** The Kubernetes CronJob `schedule` is the only time trigger. The registry `cron_expr` is a validated, human-readable mirror for display and validation only. Horae has no scheduler loop, so seeding a Kubernetes-only job with `enabled=true` cannot cause a double run. Horae only dispatches when explicitly called and does not re-evaluate `cron_expr`.

These Kubernetes-only jobs are seeded as registry mirrors. All use `reporting_medium: none` because they do not route reports through Horae.

| Job | `cron_expr` | Timezone |
| --- | --- | --- |
| `grooming-pass` | `*/25 * * * *` | `Asia/Hong_Kong` |
| `mnemosyne-backup` | `0 3 * * *` | `Asia/Hong_Kong` |
| `mnemosyne-restore-check` | `0 4 * * 0` | `Asia/Hong_Kong` |
| `oracle-parameter-review` | `0 3 * * *` | `Asia/Hong_Kong` |
| `suggest-next-refresh` | `15 * * * *` | `Asia/Hong_Kong` |
| `ux-story-generator` | `0 */3 * * *` | `Asia/Hong_Kong` |

The four Hestia-wired jobs (`grooming-pass`, `oracle-parameter-review`, `suggest-next-refresh`, and `ux-story-generator`) can also be run manually via `POST /api/v1/dispatch/{job}`. `mnemosyne-backup` and `mnemosyne-restore-check` run `python3 -m backup backup` and `python3 -m backup restore-check` in their pods, respectively. They are registry-only and cannot be dispatched through Horae.
