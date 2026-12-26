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

These Kubernetes-only jobs are seeded as registry mirrors.

| Job | `cron_expr` | Timezone | `reporting_medium` |
| --- | --- | --- | --- |
| `grooming-pass` | `*/25 * * * *` | `Asia/Hong_Kong` | `none` |
| `mnemosyne-backup` | `0 3 * * *` | `Asia/Hong_Kong` | `none` |
| `mnemosyne-restore-check` | `0 4 * * 0` | `Asia/Hong_Kong` | `none` |
| `oracle-parameter-review` | `0 3 * * *` | `Asia/Hong_Kong` | `none` |
| `scope-allocation-proposal` | `0 5 * * *` | `Asia/Hong_Kong` | `none` |
| `code-analysis-sweep` | `0 * * * *` | `Asia/Hong_Kong` | `none` |
| `qa-feature-scan` | `30 4 * * *` | `Asia/Hong_Kong` | `none` |
| `site-review-home` | `0 6 * * 1` | `Asia/Hong_Kong` | `none` |
| `site-review-vimalmenon` | `0 6 * * 1` | `Asia/Hong_Kong` | `none` |
| `suggest-next-refresh` | `15 * * * *` | `Asia/Hong_Kong` | `none` |
| `ux-story-generator` | `0 */3 * * *` | `Asia/Hong_Kong` | `none` |
| `daily-digest` | `0 4 * * *` | `UTC` | `none` |
| `agent-self-improvement-daily` | `0 2 * * *` | `Asia/Hong_Kong` | `none` |
| `agent-self-improvement-alerts` | `30 * * * *` | `Asia/Hong_Kong` | `none` |
| `health-alert-check` | `*/15 * * * *` | `Asia/Hong_Kong` | `none` |
| `story-finisher` | `*/15 * * * *` | `Asia/Hong_Kong` | `telegram` |
| `ai-po-digest` | `30 8 * * *` | `Asia/Hong_Kong` | `telegram` |
| `weight-check-reminder` | `15 6 * * 1` | `Asia/Hong_Kong` | `none` |
| `weekly-backup-check` | `0 10 * * 6` | `Asia/Hong_Kong` | `telegram` |

Hestia-wired jobs can also be run manually via `POST /api/v1/dispatch/{job}`. `mnemosyne-backup` and `mnemosyne-restore-check` run `python3 -m backup backup` and `python3 -m backup restore-check` in their pods, respectively. They are registry-only and cannot be dispatched through Horae.

### Hermes cron migration

The last eight jobs in the table (`daily-digest` through `weekly-backup-check`) run as CronJobs in the `microservices` namespace, with manifests in `homelab-army`. Disable each corresponding Hermes cron entry in the same change window before enabling its Kubernetes CronJob; never leave both active.

Use `X-API-Key` over the in-cluster service URL. Before cutover, verify that the public ingress does not inject the internal key on requests to these routes.

`mnemosyne-done-watch`, the COM-1115 done watch, and the paused jobs (`argocd-health`, `story-burst-watcher`, and Sophia accuracy check) remain on Hermes.
