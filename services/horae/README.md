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
- `GET /api/v1/jobs/{name}`
- `PUT /api/v1/jobs/{name}`
- `PATCH /api/v1/jobs/{name}`

Dispatch and reporting execution are deferred to S2.
