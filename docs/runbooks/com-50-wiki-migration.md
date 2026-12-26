# COM-50 — Backfill DynamoDB `wiki` partition into Clio PostgreSQL

Athena reads wiki data from Clio via `DYNAMO_SVC_URL=http://clio.microservices.svc.cluster.local:8000`
(now `CLIO_BACKEND=postgres`, table `vimal`). The 76 articles stored under
`app="wiki"` in the retired AWS DynamoDB `vimal` table (us-east-1) were never
copied when COM-29 retired DynamoDB, so `GET /wiki` returned an empty list and
`GET /wiki/ai-team` returned 404 (`wiki/ai-team` in the admin UI).

## What was migrated

- Source: DynamoDB `vimal` table, `app="wiki"` — **76 items** (verified with
  `aws dynamodb query --table-name vimal --key-condition-expression 'app = :a'`).
- Target: Clio PostgreSQL database `clio`, table `vimal`
  (`app TEXT, id TEXT, data JSONB, PRIMARY KEY (app, id)`), exactly the shape
  `PgStore` serves to athena's `_fetch_all_items()` / `ArticleResponse.from_dynamo()`.
- Each row's `data` JSONB preserves the full original DynamoDB item
  (`title`, `content`, `tags`, `files`, `author`, `created_at`, `updated_at`),
  with `app` and `id` in the primary-key columns (Clio re-attaches them on read).
- Only the `wiki` partition was touched; all pre-existing rows in other
  partitions (`agents`, `oracle-*`, `po`, …) were left unchanged.

## Procedure (re-runnable)

Run from `services/clio` with AWS credentials that can scan DynamoDB `vimal`
and a PostgreSQL URL that can reach the Clio PostgreSQL `vimal` table
(e.g. via `kubectl port-forward svc/clio-postgres 15432:5432`).

1. **Dry-run + snapshot** (no writes; produces the rollback snapshot and manifest):

   ```bash
   PYTHONPATH=src:../.. python3 scripts/migrate_dynamo_to_postgres.py \
     --dynamo-table vimal \
     --pg-table vimal \
     --apps wiki \
     --expected-count 76 \
     --export-file wiki-export.jsonl.gz
   ```

   Expected: `partition_count: 1`, `partitions.wiki.count: 76`,
   `checksum: 4531407f8a13ee1a0fcb4456f7e0e1aa36e396e1f4a215095390d344209db3da`.

2. **Apply + parity verify** (idempotent upsert; never touches non-wiki rows):

   ```bash
   DATABASE_URL="postgresql://<clio-user>:<password>@127.0.0.1:15432/clio" \
   PYTHONPATH=src:../.. python3 scripts/migrate_dynamo_to_postgres.py \
     --apply \
     --dynamo-table vimal \
     --pg-table vimal \
     --apps wiki \
     --expected-count 76 \
     --export-file wiki-export.jsonl.gz
   ```

   Expected report: `matched: true`, `written: 76`,
   `source_count == target_count == 76`, and identical
   `source_checksum` / `target_checksum`
   (`4531407f8a13ee1a0fcb4456f7e0e1aa36e396e1f4a215095390d344209db3da`).

3. **Independent re-verify** (read-only):

   ```bash
   DATABASE_URL=... PYTHONPATH=src:../.. python3 scripts/migrate_dynamo_to_postgres.py \
     --verify --input-file wiki-export.jsonl.gz --pg-table vimal \
     --apps wiki --expected-count 76
   ```

## Live verification (2026-12-26)

- PostgreSQL: `SELECT count(*) FROM vimal WHERE app='wiki'` → **76**.
- Athena via ingress (`Host: wiki.homelab.local`):
  - `GET /wiki` → **200**, `count: 76`
  - `GET /wiki/ai-team` → **200** (`title: "AI Team"`)
  - `GET /wiki/knowledge` → **200**, `items: 76`
  - `GET /wiki/search/ai-team` → **200**, 4 matches
  - `GET /wiki` first ids: `admin`, `admin-page-ux-audit`, `admin-pwa-accessibility-standards` …
- Previously: `/wiki` returned `{"articles":[],"count":0}` and `/wiki/ai-team`
  returned 404. Hestia's authenticated `/wiki/{article_id}` proxy now reaches
  the populated Athena data.

## Important notes

- Do **not** re-run the COM-27 full-table migration without `--apps`: the
  DynamoDB table still contains old partitions that are intentionally not in
  Clio PostgreSQL anymore; full-table apply would resurrect stale records. Use
  `--apps wiki` (or another explicit partition) for backfills.
- `wiki-export.jsonl.gz` + `.manifest.json` contain production article content;
  treat as a backup, keep them private and delete after QA sign-off/cutover.
- Rollback (if ever needed) removes only the migrated wiki keys:
  `--rollback --input-file wiki-export.jsonl.gz --pg-table vimal --apps wiki`
  (requires the PostgreSQL URL).
- The migration is idempotent (`ON CONFLICT (app, id) DO UPDATE`), so a repeat
  run with the same source is safe and verifies identical checksums.
- Contract tests: `services/athena/tests/test_models.py` asserts
  `ArticleResponse.from_dynamo()` maps a migrated wiki item losslessly;
  `services/clio/tests/test_migrate_dynamo_to_postgres.py` asserts
  `--apps wiki` writes only wiki and leaves other partitions untouched.
