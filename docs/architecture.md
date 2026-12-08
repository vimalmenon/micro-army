# Complete Automate — Application Architecture

> The Complete Automate ecosystem runs on **Olympus**, a 3-node Raspberry Pi k3s
> cluster. Twelve microservices (each named after a Greek mythological figure) plus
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
        │  proxies Clio + Pythia, health-monitors all services                       │
        └───────────────┬──────────────────────────────────┬─────────────────────────┘
                        │                                  │
              ┌─────────▼─────────┐              ┌─────────▼─────────┐
              │ Clio (DynamoDB)   │              │ Pythia (LLM)      │
              │  single source of │              │  lead oracle /    │
              │  truth            │              │  generate         │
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

  Standalone / external-facing:
    Atlas   ──► AWS S3          Clio  ──► AWS DynamoDB
    Hermes  ──► Telegram Bot API  Arachne ──► Cloudflare API (+ k8s ingresses)
    Iris    ──► SMTP            Admin (Helios) ──► Hestia + Cognito
    Sophia  ──► Athena (wiki) + Pythia (LLM)   ← RAG Q&A
```

## Services

### Clio — Κλειώ (Muse of History) · DynamoDB persistence
- **What:** The single source of truth for all data — a thin gateway over AWS DynamoDB.
- **Connects to:** AWS DynamoDB (external).
- **Connected by:** Angelos, Athena, Hestia, Iris, Orpheus, Pythia (everything persists through Clio).
- **How it works:** Exposes generic `item`/`scan` endpoints keyed by `app` partition; every service routes its reads/writes here instead of talking to DynamoDB directly.
- **Stack:** Python · FastAPI · boto3 · DynamoDB

### Atlas — Ἄτλας (Titan who held up the Heavens) · S3 storage
- **What:** File upload, serving, and management — holds all media assets (images, documents, uploads).
- **Connects to:** AWS S3 (external).
- **Connected by:** Athena (wiki attachments), Orpheus (video files).
- **How it works:** Presigned-URL upload/download against an S3 bucket; other services point users at Atlas for binary content.
- **Stack:** Python · FastAPI · boto3 · S3

### Athena — Ἀθηνᾶ (Goddess of Wisdom) · Wiki / knowledge base
- **What:** Hosts documentation, guides, and knowledge articles — the wisdom of the ecosystem.
- **Connects to:** Clio (article storage, `app="wiki"`), Atlas (file attachments).
- **Connected by:** the wiki frontend, and **Sophia** for RAG retrieval.
- **How it works:** CRUD + `search` over Markdown articles; read routes are public, write routes require a Cognito `require_user` token.
- **Stack:** Python · FastAPI · Markdown

### Pythia — Πυθία (Oracle of Delphi) · AI / LLM
- **What:** AI-powered insights — lead collection, scoring & enrichment, plus a generic `POST /generate` endpoint.
- **Connects to:** Clio (storage), DeepSeek (`deepseek-chat` via `api.deepseek.com/v1`) for the LLM.
- **Connected by:** Angelos (enrich contact messages), Hestia (admin LLM features), Sophia (RAG answer generation).
- **How it works:** Calls the LLM's `chat/completions` through a shared `llm.py`; exposes `POST /generate` so other services can generate answers.
- **Stack:** Python · FastAPI · DeepSeek · DynamoDB

### Sophia — Σοφία (Goddess of Wisdom) · RAG Q&A assistant
- **What:** Answers natural-language questions about the architecture — "what is X", "what's it connected to", "how does it work".
- **Connects to:** Athena (wiki, retrieval), Pythia (LLM, generation).
- **Connected by:** the admin dashboard (via the `/ask-api/` proxy).
- **How it works:** Tokenizes the question into keywords, searches Athena, builds a context, and asks Pythia to generate a grounded, cited answer.
- **Stack:** Python · FastAPI · httpx

### Angelos — Ἄγγελος (Messenger Deity) · Contact form API
- **What:** Processes incoming messages from the marketing-site contact form — validates, stores, routes.
- **Connects to:** Clio (store messages), Iris (email the team), Pythia (LLM enrichment).
- **Connected by:** the marketing site (`completeautomate.com`).
- **How it works:** Accepts a public `POST`, persists via Clio, fires an email via Iris, and optionally enriches/scored via Pythia.
- **Stack:** Python · FastAPI · DynamoDB

### Iris — Ἶρις (Goddess of Messages) · Email delivery
- **What:** Outbound email — transactional messages, notifications, automated correspondence.
- **Connects to:** Clio (log/history), SMTP (external).
- **Connected by:** Angelos, Hestia.
- **How it works:** Renders and sends email over SMTP, records the send in Clio.
- **Stack:** Python · FastAPI · SMTP

### Hestia — Ἑστία (Goddess of the Hearth) · Backend API gateway
- **What:** The central API gateway and service-health monitor — the hearth fire connecting the microservices.
- **Connects to:** Clio, Pythia, and the in-cluster k8s API (deployments/nodes for health & version).
- **Connected by:** the admin dashboard (Helios).
- **How it works:** Proxies admin requests to Clio/Pythia, enforces server-side Cognito `require_admin` on privileged routes, and aggregates `/api/v1/services/status` health + deployed image tags.
- **Stack:** Python · FastAPI · k8s

### Hermes — Ἑρμῆς (Messenger of the Gods) · Telegram messaging
- **What:** Sends messages to Telegram via the Bot API — notifications and alerts to the team chat.
- **Connects to:** Telegram Bot API (external).
- **Connected by:** the Hermes agent (posts to `/send` / `/send-html`).
- **How it works:** Thin wrapper over the Telegram Bot API; `POST /send` with a bot token + chat id.
- **Stack:** Python · FastAPI · Telegram Bot API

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

- **AWS DynamoDB** — via Clio (all structured data).
- **AWS S3** — via Atlas (all binary/media).
- **AWS Cognito** — user pool `krishivmenon`, Google IdP, per-app clients & scopes.
- **Telegram Bot API** — via Hermes (notifications).
- **Cloudflare API** — via Arachne (tunnel config).
- **DeepSeek** — via Pythia (LLM).
- **SMTP** — via Iris (email).
