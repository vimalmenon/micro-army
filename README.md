# 🪖 micro-army

Microservices army — backend services running on the homelab k3s cluster.

## Services

| Service | Description | Stack |
|---|---|---|
| **clio** | DynamoDB gateway — single source of truth for all data | FastAPI + boto3 |
| **pythia** | Lead oracle — AI-powered lead collection, scoring & enrichment + `POST /generate` | FastAPI + DeepSeek + DynamoDB |
| **sophia** | Temporary compatibility proxy to Hestia's former Sophia endpoints | FastAPI + httpx |
| **angelos** | Contact form — public message intake | FastAPI + Clio |
| **iris** | Email delivery — transactional messages | FastAPI + SMTP |
| **hermes** | Telegram messaging — notifications & alerts to the team chat | FastAPI + Telegram Bot API |
| ~~helios~~ | Admin dashboard — **moved to vimalmenon/web/apps/admin** | React + Vite |
| **hestia** | Admin API, RAG assistant, product-owner, content & anomaly workflows | FastAPI + httpx |
| **atlas** | S3 storage service — file uploads & retrieval | FastAPI + boto3 |
| **athena** | Wiki service — knowledge base with Markdown support | FastAPI |
| **orpheus** | YouTube service — video metadata & content management | FastAPI |
| **arachne** | Tunnel sync — reconciles k3s ingresses with Cloudflare Tunnel | Python |
| **arch** | Landing page — static marketing site | Static HTML |
| **azure-quiz** | AZ-104 quiz app — Azure certification practice | React (retired) |

## Architecture

Full application architecture — what each service is, what it's connected to, and how it works — lives in [`docs/architecture.md`](docs/architecture.md).

- 12 microservices + 3 web apps, all on the **Olympus** k3s cluster
- Single source of truth: **Clio** (DynamoDB) and **Atlas** (S3)
- API gateway: **Hestia** → proxies Clio/Pythia, enforces admin auth
- RAG Q&A: **Hestia** → retrieves from Athena, generates via Pythia
- External: AWS DynamoDB / S3 / Cognito, Telegram, Cloudflare, DeepSeek, SMTP

## Structure

```
micro-army/
├── services/
│   └── <service-name>/
│       ├── src/          # Python source code (where applicable)
│       ├── public/       # Static assets (where applicable)
│       ├── Dockerfile
│       └── requirements.txt
└── README.md
```

Each service is deployed on the cluster via ArgoCD from the [homelab-army](https://github.com/vimalmenon/homelab-army) repo.
