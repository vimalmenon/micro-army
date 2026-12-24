# rag-orchestrator

RAG and LLM orchestration extracted from Hestia. It searches Athena, queries
Loki for log questions, delegates generation to Pythia, and stores Sophia
conversation documents in Clio.

## Endpoints

- `GET /health`
- `POST /query` — canonical internal RAG query (retrieval + prompt assembly + Pythia generation)
- `POST /rag/answer`, `/rag/ask`, `/rag/ask-logs`
- `GET /rag/ask/threads`, `/rag/ask/threads/{id}`
- `GET /rag/ask/conversations`, `/rag/ask/conversations/{id}`
- `POST /rag/conversations/turns`, `/rag/generate-text`, `/rag/generate`

## Environment

`PYTHIA_SVC_URL`, `ATHENA_SVC_URL`, `CLIO_SVC_URL`, `LOKI_SVC_URL`,
`MAX_ARTICLES`, `HISTORY_MAX_TURNS`, `HISTORY_MAX_CHARS`,
`HISTORY_MAX_CHARS_PER_TURN`, and `LOG_LIMIT`.
