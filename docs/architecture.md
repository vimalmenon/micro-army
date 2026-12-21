# Complete Automate — Application Architecture

> The Complete Automate ecosystem runs on **Olympus**, a 3-node Raspberry Pi k3s
> cluster. Fifteen microservices (each named after a Greek mythological figure) plus
> three web apps. Every microservice lives in the `microservices` namespace and talks
> over Kubernetes DNS: `<name>.microservices.svc.cluster.local:8000`.

## Connection map

```
                          ┌─────────────────────────────────────────┐
                          │  Web apps (React / Vite, behind nginx)  │
                          │  admin · marketing · portfolio          │
                          └────────────────────┬────────────────────┘
                                               │ HTTPS (Cognito auth)
                                               ▼
        ┌───────────────────────────── Hestia (API gateway) ─────────────────────────┐
        │  proxies Clio + Pythia + rag-orchestrator, health-monitors all services    │
        └───────────────┬──────────────────────────────────┬─────────────────────────┘
                        │                                  │
              ┌─────────▼─────────┐              ┌─────────▼─────────┐
              │ Clio (DynamoDB)   │              │ Pythia (LLM)      │
              │  structured app/ │              │  lead oracle /   │
              │  service data    │              │  generate        │
              └─────────┬─────────┘              └─────────┬─────────┘
                        │                                  │
      ┌─────────┬───────┼────────┬─────────┐               ▼
      │         │       │        │         │       DeepSeek (external LLM)
      ▼         ▼       ▼        ▼         ▼
  Athena    Angelos  Iris   Orpheus   (all read/write Clio)
  (wiki)    (contact) (email) (YouTube)
      │         │
      │         ├──────► Iris (email delivery)
      │         └──────► Pythia (enrich contact messages)
      ▼
  Atlas (S3)  ◄────── Orpheus (video files) & Athena (attachments)

  Hestia ──► Mnemosyne (SQLite/NFS; authoritative COM issue store)

  rag-orchestrator ──► Athena (search) · Loki (log questions) · Pythia (generation)
                   └──► Clio (Sophia conversations)
  Horae ──► Clio (cron-jobs registry) · Hermes (Telegram) · Iris (email)

  Standalone / external-facing:
    Atlas   ──► AWS S3          Clio  ──► AWS DynamoDB
    Hermes  ──► Telegram Bot API  Arachne ──► Cloudflare API (+ k8s ingresses)
    Iris    ──► SMTP            Admin (Helios) ──► Hestia + Cognito
    Sophia  ──► Hestia  ← temporary compatibility proxy; RAG lives in rag-orchestrator
```

## Services

### Clio — Κλειώ (Muse of History) · DynamoDB persistence
- **What:** The source of truth for structured app/service data via AWS DynamoDB. Mnemosyne owns COM backlog and stories.
- **Connects to:** AWS DynamoDB (external).
- **Connected by:** Angelos, Athena, Argus, Hestia, Horae, Iris, Orpheus, Pythia, rag-orchestrator for DynamoDB-backed data.
- **How it works:** Exposes generic `item`/`scan` endpoints keyed by `app` partition so services do not talk to DynamoDB directly.
- **Stack:** Python · FastAPI · boto3 · DynamoDB

### Atlas — Ἄτλας (Titan who held up the Heavens) · S3 storage
- **What:** File upload, serving, and management — holds all media assets (images, documents, uploads).
- **Connects to:** AWS S3 (external).
- **Connected by:** Athena (wiki attachments), Argus (screenshots), Orpheus (video files).
- **How it works:** Presigned-URL upload/download against an S3 bucket; other services point users at Atlas for binary content.
- **Stack:** Python · FastAPI · boto3 · S3

### Argus — Ἄργος (All-Seeing Guardian) · Screenshot library
- **What:** Stores and lists UI screenshots for the admin dashboard.
- **Connects to:** Atlas (S3 uploads), Clio (`app="screenshots"` metadata).
- **Connected by:** the admin dashboard (via Hestia's admin-gated `/api/v1/screenshots`).
- **How it works:** Uploads a base64 image (or reference URL) tagged with scene + website; the image goes to Atlas S3 and the record to Clio.
  See [ADR COM-631: Argus capture and vision analysis](adr/COM-631-argus-capture-vision.md) for the capture Jobs, vision analysis and suggestion API design.
- **Stack:** Python · FastAPI · boto3 · S3

### Athena — Ἀθηνᾶ (Goddess of Wisdom) · Wiki / knowledge base
- **What:** Hosts documentation, guides, and knowledge articles — the wisdom of the ecosystem.
- **Connects to:** Clio (article storage, `app="wiki"`), Atlas (file attachments).
- **Connected by:** the wiki frontend and **rag-orchestrator** for RAG retrieval.
- **How it works:** CRUD + `search` over Markdown articles; read routes are public, write routes require a Cognito `require_user` token.
- **Stack:** Python · FastAPI · Markdown

### Pythia — Πυθία (Oracle of Delphi) · AI / LLM
- **What:** AI-powered insights — lead collection, scoring & enrichment, plus a generic `POST /generate` endpoint.
- **Connects to:** Clio (storage), DeepSeek (`deepseek-chat` via `api.deepseek.com/v1`) for the LLM.
- **Connected by:** Angelos (enrich contact messages), rag-orchestrator (RAG answer generation).
- **How it works:** Calls the LLM's `chat/completions` through a shared `llm.py`; exposes `POST /generate` so other services can generate answers.
- **Stack:** Python · FastAPI · DeepSeek · DynamoDB

### Sophia — Σοφία (Goddess of Wisdom) · Compatibility proxy
- **What:** Temporarily forwards former Sophia API paths to Hestia; RAG now lives in rag-orchestrator, not Hestia.
- **Connected by:** existing clients including the admin dashboard's `/ask-api/` proxy.
- **How it works:** Forwards requests and authorization to Hestia until clients and ingress routing migrate.

### Angelos — Ἄγγελος (Messenger Deity) · Contact form API
- **What:** Processes incoming messages from the marketing-site contact form — validates, stores, routes.
- **Connects to:** Clio (store messages), Iris (email the team), Pythia (LLM enrichment).
- **Connected by:** the marketing site (`completeautomate.com`).
- **How it works:** Accepts a public `POST`, persists via Clio, fires an email via Iris, and optionally enriches/scores via Pythia.
- **Stack:** Python · FastAPI · DynamoDB

### Iris — Ἶρις (Goddess of Messages) · Email delivery
- **What:** Outbound email — transactional messages, notifications, automated correspondence.
- **Connects to:** Clio (log/history), SMTP (external).
- **Connected by:** Angelos, Hestia.
- **How it works:** Renders and sends email over SMTP, records the send in Clio.
- **Stack:** Python · FastAPI · SMTP

### Mnemosyne — Μνημοσύνη (Titaness of Memory) · Issue store
- **What:** NFS-backed SQLite issue store for the COM team backlog and stories, replacing Linear (frozen read-only after the 2026-12-16 cutover).
- **Connects to:** NFS (PVC `mnemosyne-data`, with the SQLite database at `/data/mnemosyne.db` and nightly snapshots in `/data/backups`).
- **Connected by:** Hestia, which reads and writes issues at `http://mnemosyne.microservices.svc.cluster.local:8000` when `ISSUE_STORE=mnemosyne`.
- **How it works:** API-key-gated CRUD at `/api/v1/issues`, with per-issue `/state`, `/priority`, `/assignee`, `/labels`, and `/comments` endpoints. Each issue has a title, description, priority, state, parent, assignee, labels, and a `linear_id` tracking the migrated Linear issue. `mnemosyne-backup` (`0 3 * * *`) takes nightly SQLite snapshots with 14-day retention; `mnemosyne-restore-check` (`0 4 * * 0`) verifies restores weekly. An optional off-PVC copy can fail without failing the backup.
- **Stack:** Python · FastAPI · SQLite · NFS

### Hestia — Ἑστία (Goddess of the Hearth) · Backend API gateway
- **What:** The central API gateway, product-owner and content workflows, and service-health monitor; RAG/LLM orchestration moved to rag-orchestrator, which Hestia proxies.
- **Connects to:** Clio, Pythia, rag-orchestrator, Prometheus, DeepSeek search, the in-cluster k8s API, and Mnemosyne for issues when `ISSUE_STORE=mnemosyne`. Linear is frozen and read-only, retained for legacy imports and fallback reads.
- **Connected by:** the admin dashboard (Helios).
- **How it works:** Proxies admin requests to Clio/Pythia/rag-orchestrator, routes issue CRUD to Mnemosyne in the current configuration, enforces Cognito `require_admin` on privileged routes, and aggregates service health and image tags.
- **Stack:** Python · FastAPI · k8s

### Horae — Ὥραι (Goddesses of the Hours) · Cron-job registry
- **What:** Owns the Clio `app="cron-jobs"` registry for scheduled jobs.
- **Connects to:** Clio (the `app="cron-jobs"` registry + audit), Hermes (Telegram reports), Iris (email reports).
- **Connected by:** registered jobs.
- **How it works:** Validates cron, timezone, and target configuration; dispatches registered jobs over HTTP (never a shell); reports via Hermes (`POST /send-html`) or Iris (`POST /email`).
- **Stack:** Python · FastAPI · HTTP

### Hermes — Ἑρμῆς (Messenger of the Gods) · Telegram messaging
- **What:** Sends messages to Telegram via the Bot API — notifications and alerts to the team chat.
- **Connects to:** Telegram Bot API (external).
- **Connected by:** the Hermes agent (posts to `/send` / `/send-html`).
- **How it works:** Thin wrapper over the Telegram Bot API; `POST /send` with a bot token + chat id.
- **Stack:** Python · FastAPI · Telegram Bot API

### rag-orchestrator — RAG & LLM orchestration
- **What:** RAG & LLM orchestration, extracted from Hestia.
- **Connects to:** Athena, Loki, Pythia, Clio.
- **Connected by:** Hestia, which proxies `/ask` and `/rag/*` with admin gating.
- **How it works:** Searches Athena, answers log questions via Loki, delegates generation to Pythia, and stores Sophia conversations in Clio.
- **Stack:** Python · FastAPI

### Orpheus — Ὀρφεύς (Musician who Charmed All) · YouTube processing
- **What:** Downloads, processes, and manages YouTube video content — transcribing, summarizing, cataloguing.
- **Connects to:** Clio (metadata), Atlas (S3 video/audio files).
- **Connected by:** admin jobs / scheduled processing.
- **How it works:** `yt-dlp` fetch + FFmpeg processing, persists metadata in Clio and media in Atlas.
- **Stack:** Python · yt-dlp · FFmpeg

### Arachne — Ἀράχνη (Weaver turned Spider) · Cloudflare tunnel sync
- **What:** Syncs Cloudflare tunnel configuration — weaving the web of secure connections exposing internal services.
- **Connects to:** Cloudflare API (external), the cluster's Ingress objects.
- **Connected by:** a CronJob (every 15 min).
- **How it works:** Reads k3s Ingress hosts and reconciles them into the Cloudflare tunnel's public hostname → internal route map.
- **Stack:** Python · Cloudflare · k8s

### Admin (Helios) — Ἥλιος (Titan of the Sun) · Admin dashboard
- **What:** The React admin UI — dashboards, service health, bookmarks, and management panels.
- **Connects to:** Hestia (via `/admin-api`), AWS Cognito (Google sign-in).
- **Connected by:** users in the browser.
- **How it works:** SPA served by nginx; all data calls go through Hestia, carrying the Cognito access token for server-side authorization.
- **Stack:** React · Tailwind · TypeScript

## Web apps

| App | URL | Backend | Auth |
|-----|-----|---------|------|
| Admin dashboard | `admin.completeautomate.com` | Hestia | Cognito (`require_admin`) |
| Marketing site | `completeautomate.com` | Angelos (contact form) | Cognito Hosted UI |
| Portfolio | `vimalmenon.com` | Hestia (portfolio data) | none |

## External services

- **AWS DynamoDB** — via Clio for structured app/service data. COM issues live in Mnemosyne's NFS-backed SQLite database.
- **AWS S3** — via Atlas for binary/media assets.
- **AWS Cognito** — user pool `krishivmenon`, Google IdP, per-app clients & scopes.
- **Telegram Bot API** — via Hermes (notifications).
- **Cloudflare API** — via Arachne (tunnel config).
- **DeepSeek** — via Pythia (LLM).
- **SMTP** — via Iris (email).
