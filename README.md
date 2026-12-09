# 🪖 micro-army

Microservices army — backend services running on the homelab k3s cluster.

## Services

| Service | Description | Stack |
|---|---|---|
| **clio** | DynamoDB gateway — single source of truth for all data · [Swagger access](services/clio/README.md#api-documentation) | FastAPI + boto3 |
| **pythia** | Lead oracle — AI-powered lead collection, scoring & enrichment + `POST /generate` · [Swagger access](services/pythia/README.md#api-documentation) | FastAPI + DeepSeek + DynamoDB |
| **sophia** | Temporary compatibility proxy to Hestia's former Sophia endpoints · [Swagger UI](https://hestia.completeautomate.com/docs#/) | FastAPI + httpx |
| **angelos** | Contact form — public message intake · [Swagger UI](https://messages.completeautomate.com/docs#/) | FastAPI + Clio |
| **iris** | Email delivery — transactional messages · [Swagger access](services/iris/README.md#api-documentation) | FastAPI + SMTP |
| **hermes** | Telegram messaging — notifications & alerts to the team chat · [Swagger access](services/hermes/README.md#api-documentation) | FastAPI + Telegram Bot API |
| ~~helios~~ | Admin dashboard — **moved to vimalmenon/web/apps/admin** | React + Vite |
| **hestia** | Admin API, RAG assistant, product-owner, content & anomaly workflows · [Swagger UI](https://hestia.completeautomate.com/docs#/) | FastAPI + httpx |
| **atlas** | S3 storage service — file uploads & retrieval · [Swagger access](services/atlas/README.md#api-documentation) | FastAPI + boto3 |
| **athena** | Wiki service — knowledge base with Markdown support · [Swagger UI](https://wiki.completeautomate.com/docs#/) | FastAPI |
| **orpheus** | YouTube service — video metadata & content management · [Swagger access](services/orpheus/README.md#api-documentation) | FastAPI |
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
