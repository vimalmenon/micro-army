# 🪖 micro-army

Microservices army — backend services running on the homelab k3s cluster.

## Services

| Service | Description | Stack |
|---|---|---|
| **clio** | DynamoDB gateway — source of truth for structured app/service data, except COM backlog and stories in Mnemosyne · [Swagger access](services/clio/README.md#api-documentation) | FastAPI + boto3 |
| **pythia** | Lead oracle — AI-powered lead collection, scoring & enrichment + `POST /generate` · [Swagger access](services/pythia/README.md#api-documentation) | FastAPI + DeepSeek + DynamoDB |
| **sophia** | Temporary compatibility proxy to Hestia's former Sophia endpoints; RAG moved to rag-orchestrator · [Swagger UI](https://hestia.completeautomate.com/docs#/) | FastAPI + httpx |
| **angelos** | Contact form — public message intake · [Swagger UI](https://messages.completeautomate.com/docs#/) | FastAPI + Clio |
| **iris** | Email delivery — transactional messages · [Swagger access](services/iris/README.md#api-documentation) | FastAPI + SMTP |
| **hermes** | Telegram messaging — notifications & alerts to the team chat · [Swagger access](services/hermes/README.md#api-documentation) | FastAPI + Telegram Bot API |
| ~~helios~~ | Admin dashboard — **moved to vimalmenon/web/apps/admin** | React + Vite |
| **hestia** | Admin API, RAG proxy, product-owner, content & anomaly workflows · [Swagger UI](https://hestia.completeautomate.com/docs#/) | FastAPI + httpx |
| **atlas** | S3 storage service — file uploads & retrieval · [Swagger access](services/atlas/README.md#api-documentation) | FastAPI + boto3 |
| **athena** | Wiki service — knowledge base with Markdown support · [Swagger UI](https://wiki.completeautomate.com/docs#/) | FastAPI |
| **orpheus** | YouTube service — video metadata & content management · [Swagger access](services/orpheus/README.md#api-documentation) | FastAPI |
| **arachne** | Tunnel sync — reconciles k3s ingresses with Cloudflare Tunnel | Python |
| **argus** | Screenshot library — uploads screenshots to Atlas and records metadata in Clio | FastAPI + Atlas + Clio |
| **horae** | Cron-job registry — validates and dispatches registered jobs over HTTP; reports via Hermes or Iris | FastAPI + Clio + Hermes + Iris |
| **mnemosyne** | Issue store — COM team backlog and stories, replacing Linear (SQLite on node-local disk; NFS only for backups) | FastAPI + SQLite |
| **rag-orchestrator** | RAG & LLM orchestration — searches Athena, answers log questions via Loki, delegates generation to Pythia, stores Sophia conversations in Clio | FastAPI + Athena + Loki + Pythia + Clio |
| **agora** | Authenticated gateway — one gate in front of every upstream API (Clio, Grafana, GitHub) via a declarative registry + per-token rate limits | FastAPI + httpx |
| **report** | Report service — grooming/cycle duration stats, lane throughput, priority mix | FastAPI (no image yet) |
| **arch** | Landing page — static marketing site | Static HTML |
| **azure-quiz** | AZ-104 quiz app — Azure certification practice | React (retired) |

`agora` and `report` are source-only for now — no homelab-army manifests yet.

## Architecture

Full application architecture — what each service is, what it's connected to, and how it works — lives in [`docs/architecture.md`](docs/architecture.md).

- 16 containerized microservices plus a report service, all on the **Olympus** k3s cluster (the web apps — admin, marketing, portfolio — moved to [vimalmenon/web](https://github.com/vimalmenon/web))
- Sources of truth: **Clio** (DynamoDB) for structured app/service data, **Atlas** (S3) for binary assets, and **Mnemosyne** (SQLite, node-local) for COM backlog and stories
- API gateway: **Hestia** → proxies Clio/Pythia, enforces admin auth
- RAG Q&A: **rag-orchestrator** → retrieves from Athena, generates via Pythia (proxied by Hestia)
- External: AWS DynamoDB / S3 / Cognito, Telegram, Cloudflare, DeepSeek, SMTP

## Structure

```
micro-army/
├── services/
│   └── <service-name>/
│       ├── src/          # Python source code (where applicable)
│       ├── tests/
│       ├── Dockerfile    # containerized services
│       └── requirements.txt
├── shared/               # shared Python helpers (correlation, health, logging, metrics)
├── docs/                 # architecture, reviews, plans
├── k8s/                  # local/dev manifests
├── wiki/                 # product decisions & story structure
└── README.md
```

Each service is deployed on the cluster via ArgoCD from the [homelab-army](https://github.com/vimalmenon/homelab-army) repo.
