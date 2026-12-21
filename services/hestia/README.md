# Hestia — Admin Backend API

**Goddess of the Hearth — the warm center of the home**

Hestia (Ἑστία) was the goddess of the hearth, home, and domestic life. Every household and city maintained her sacred flame — the central, stabilizing presence around which everything revolved.

**Why Hestia?**

This microservice is the backend API for the admin dashboard. It proxies requests to Clio (data), Pythia (leads), and other services, providing a single stable access point. Like Hestia's hearth at the center of the home, this service is the warm, reliable middle layer that ties the admin experience together.

**Domain:** Admin API, RAG Q&A, product-owner, content workflows and anomaly detection
**Stack:** FastAPI + httpx
**Dependencies:** Clio, Pythia, Athena, Loki, Prometheus, Linear and DeepSeek search
**Auth:** AWS Cognito — every route is gated by `require_admin` (verifies the Cognito JWT and requires the `Admin` group) except:

- `/health` — liveness/readiness probes (public)
- `/metrics` — Prometheus scraping (public)
- `POST /messages` — the public contact form (served by Angelos, not here)

Everything else returns 401 without a valid token: `/ask`, `/ask-logs`, `/po/*`,
`/blog/items`, `/script/items`, `/anomalies`, `/portfolio`, `/messages`,
`/leads`, `/api/v1/services/status`, `/api/v1/cluster/nodes`.

**API documentation:** [Hestia Swagger UI](https://hestia.completeautomate.com/docs#/)

The admin dashboard (`admin.completeautomate.com`) is a static SPA with no backend
proxy — its nginx serves only the built bundle, and the frontend calls this API
directly at `https://hestia.completeautomate.com` (cross-origin, CORS enabled).
The former Sophia routes are available at their existing paths on Hestia:
`/ask`, `/ask-logs`, `/po/*`, `/blog/*`, `/script/*` and `/anomalies`. The Swagger UI will include these routes once
the updated Hestia image is deployed.

### Migration and deployment

Before deploying the Sophia proxy, deploy the updated Hestia image and copy
Sophia's configured environment variables and secret references to the Hestia
deployment. In particular, configure `LINEAR_API_KEY` and `DEEPSEEK_API_KEY`
where those features are used, and ensure the Cognito pool, client and admin
group match the former Sophia deployment. Do not copy secret values into this
repository. Preserve any non-default service URLs and settings: `ATHENA_SVC_URL`,
`PYTHIA_SVC_URL`, `CLIO_SVC_URL`, `LOKI_SVC_URL`, `PROMETHEUS_SVC_URL`,
`GRAFANA_SVC_URL`, `DEEPSEEK_SEARCH_BASE_URL`, `MAX_ARTICLES`, `LOG_LOOKBACK`,
`LOG_LIMIT`, `BASELINE_LOOKBACK`, `BASELINE_STEP` and `Z_THRESHOLD`.

The compatibility proxy uses `HESTIA_SVC_URL` (default
`http://hestia.microservices.svc.cluster.local:8000`). After all consumers and
ingress routes point to Hestia, the Sophia deployment can be retired. Deployment
manifests and ingress routing live in the separate homelab-army repository.

### Storage strategy

DynamoDB is the single source of truth for wiki articles (`app="wiki"`) and
code-analysis findings (`app="code-analysis"`). The repository clone cache
lives in an emptyDir-backed directory (`CODE_ANALYSIS_CACHE_DIR`, default
`/var/cache/code-analysis`), so it is ephemeral and rebuildable after a pod
restart; no PVC is used.

Grooming stores its split plan, progress, and exclusive `split_owner` claim in
Clio under `app="grooming-split"` and the parent story ID. Failed attempts resume
the saved plan. An abandoned claim expires after 10 minutes, letting a later
pass resume without manual cleanup.

Backlog readiness excludes headers labeled `epic` or `split-epic`. Having child
stories alone does not exclude a main story from readiness checks.

## Feature catalog

| Slug | Name | Owning agent | Routes | Doc slug |
| --- | --- | --- | --- | --- |
| `product-owner` | Product Owner | Product Owner | `/product-owner/overview`, `/product-owner/epics`, `/stories/backlog`, `/stories/create` | `product-owner` |
| `oracle` | Oracle | Business Oracle | `/oracle` | `oracle` |
| `blog-writer` | Blog Writer | Blog Writer | `/blog-writer` | `blog-writer` |
| `youtube-script` | YouTube Script | YouTube Script Writer | `/youtube-script` | `youtube-script` |
| `code-analyst` | Code Analyst | Code Analyst (Apollo) | `/code-analyst` | `code-analyst` |
| `wiki` | Wiki | Wiki (Athena) | `/wiki` | `wiki` |
| `qa` | Q&A | Q&A | `/qa` | `qa` |
| `ux-designer` | UX Designer | UX Designer (Argus) | `/screenshots` | `ux-designer` |
| `marketing` | Marketing | Marketing | `/leads` | `marketing` |
| `observability` | Observability | Observability | `/architecture`, `/anomalies`, `/release-notes`, `/logs`, `/activity`, `/metrics`, `/alerts` | `observability` |
| `seo` | SEO | SEO Agent | `/seo` | `seo` |
| `content-strategy` | Content Strategy | Content Strategist Agent | `/content-strategy` | `content-strategy` |
