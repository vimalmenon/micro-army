# COM-27 — DynamoDB `vimal` → PostgreSQL KV migration runbook

One-off ETL for the Clio DynamoDB `vimal` table (~92,566 items / ~69 MB across
~60 app partitions such as `agent-lessons`, `code-analysis`, `story-features`)
into the PostgreSQL KV table owned by COM-26 (`app TEXT`, `id TEXT`,
`data JSONB`, `PRIMARY KEY (app, id)`).

Script: [`services/clio/scripts/migrate_dynamo_to_postgres.py`](../services/clio/scripts/migrate_dynamo_to_postgres.py)

## What the script does

- **Full-table scan**: pages through every DynamoDB `vimal` item, so every app
  partition is covered without a hard-coded partition list. `--apps` can scope
  a subset (for resume/tests); the default is every partition.
- **Deterministic snapshot**: writes a gzipped JSONL export
  (`vimal-dynamo-export.jsonl.gz`) with one record per line:
  `{"app": "...", "id": "...", "data": {<original DynamoDB item>}}`.
  `data` keeps the complete original item (including `app`/`id`) so Clio's
  `pg_store` can serve `get_item`/`query`/`scan` without lossy field mapping.
  A sibling `.manifest.json` records the record count, partition count, and
  per-partition + overall SHA-256 checksums.
- **Idempotent apply**: batched
  `INSERT ... ON CONFLICT (app, id) DO UPDATE SET data = EXCLUDED.data` in one
  transaction, so re-running the migration cannot create duplicates.
- **Parity verification**: compares source vs PostgreSQL row counts (total and
  per app partition) and SHA-256 checksums over sorted canonical JSON
  (`app`, `id`, `data`), then exits non-zero on any mismatch.
- **Rollback support**: `--rollback --input-file <snapshot>` deletes the
  migrated `(app, id)` keys from PostgreSQL; the DynamoDB table is never
  modified.
- **Normalization**: DynamoDB `Decimal` values become `int` when integral and
  `float` otherwise, sets become sorted lists, binary becomes base64; checksums
  are computed after normalization so JSONB round-trips match.
- **Secrets**: database URLs are redacted from error messages and never printed.
  The snapshot contains production data — store it with the same care as a
  database backup and remove it after QA sign-off/cutover.

## Post-cutover partial backfills

If a single partition is found missing after DynamoDB retirement (e.g. COM-50's
`app="wiki"` 76 articles), backfill only that partition with the same script:

```bash
PYTHONPATH=src:../.. python3 scripts/migrate_dynamo_to_postgres.py --apply \
  --dynamo-table vimal --pg-table vimal --apps wiki \
  --expected-count 76 --export-file wiki-export.jsonl.gz
```

Always pass `--apps <partition>` for partial backfills: the DynamoDB table still
holds old partitions that are intentionally absent from PostgreSQL; a full-table
apply would resurrect stale records. See `com-50-wiki-migration.md`.

## Preconditions

- COM-26 (`clio` `pg_store` backend) has created or agreed on the target table
  and the `CLIO_DATABASE_URL` / `DATABASE_URL` secret; set `--pg-table`
  (or `CLIO_PG_TABLE`) to that table name. The script's default is `clio_kv`
  with the schema above and can `CREATE TABLE IF NOT EXISTS` it.
- AWS credentials can `dynamodb:Scan` the `vimal` table (or use an existing
  export snapshot via `--input-file`).
- `psycopg[binary]` is available in the runtime executing the script.
- Take a PostgreSQL backup of the target table before applying if it already
  has rows that must be preserved:

  ```bash
  pg_dump "$DATABASE_URL" -t "$CLIO_PG_TABLE" -Fc \
    -f clio-kv-pre-dynamo-cutover.dump
  ```

## Runbook

1. **Dry-run / pre-flight** (no writes; reports partition inventory, counts and
   checksum; use `--export-file` to save the rollback snapshot):

   ```bash
   cd services/clio
   PYTHONPATH=src:../.. python3 scripts/migrate_dynamo_to_postgres.py \
     --dynamo-table vimal \
     --pg-table "${CLIO_PG_TABLE:-clio_kv}" \
     --expected-count 92566 \
     --export-file vimal-dynamo-export.jsonl.gz
   ```

   Confirm the report shows the expected ~60 partitions, 92,566 records, and a
   `checksum` recorded in `vimal-dynamo-export.jsonl.gz.manifest.json`.

2. **Apply + automatic verification** (writes snapshot if not already present,
   creates the table if missing, upserts, then verifies parity):

   ```bash
   PYTHONPATH=src:../.. python3 scripts/migrate_dynamo_to_postgres.py \
     --apply \
     --database-url "$DATABASE_URL" \
     --pg-table "${CLIO_PG_TABLE:-clio_kv}" \
     --dynamo-table vimal \
     --expected-count 92566 \
     --export-file vimal-dynamo-export.jsonl.gz
   ```

   Exit 0 requires `matched: true` with `source_count == target_count == 92566`
   and identical `source_checksum`/`target_checksum` overall and per partition.

3. **Independent re-verify** (read-only; safe to repeat from snapshot even after
   DynamoDB is retired):

   ```bash
   PYTHONPATH=src:../.. python3 scripts/migrate_dynamo_to_postgres.py \
     --verify \
     --input-file vimal-dynamo-export.jsonl.gz \
     --database-url "$DATABASE_URL" \
     --pg-table "${CLIO_PG_TABLE:-clio_kv}" \
     --expected-count 92566
   ```

4. **Cutover**: COM-28 flips Clio to the PostgreSQL backend (dual-write window
   then backend flag). Do not delete the DynamoDB table until COM-29.

## Rollback plan

The DynamoDB `vimal` table is read-only during this migration and remains the
source of truth until COM-28/COM-29. If verification fails before cutover, do
not cut over; re-run `--verify` and investigate the reported partition/checksum.

If rollback is required after apply/cutover:

1. **Immediate traffic rollback (no data loss)**: switch Clio's backend flag back
   to DynamoDB (reverse of COM-28). Reads/writes resume against the untouched
   DynamoDB table.
2. **Drain/stop dual-write** (if enabled) before deleting PostgreSQL rows.
3. **Clean PostgreSQL KV table** — either delete only the migrated keys using
   the snapshot, or restore the pre-migration dump:

   ```bash
   # Option A: delete the migrated keys recorded in the snapshot
   PYTHONPATH=src:../.. python3 scripts/migrate_dynamo_to_postgres.py \
     --rollback \
     --input-file vimal-dynamo-export.jsonl.gz \
     --database-url "$DATABASE_URL" \
     --pg-table "${CLIO_PG_TABLE:-clio_kv}"

   # Option B: restore the table to its pre-migration state
   pg_restore --clean --if-exists -t "$CLIO_PG_TABLE" \
     -d "$DATABASE_URL" clio-kv-pre-dynamo-cutover.dump
   ```

4. **Confirm parity again**: `--verify` should fail with row count mismatch (0
   rows expected) or, after re-import, pass with the manifest checksum. To
   re-import from the snapshot without DynamoDB, run step 2 with
   `--input-file vimal-dynamo-export.jsonl.gz` in place of the DynamoDB scan.
5. Record the incident, keep `vimal-dynamo-export.jsonl.gz` +
   `.manifest.json` until COM-29 removes the DynamoDB table.

## Validation checklist

- [ ] Dry-run reports `partition_count` ≈ 60 (all app partitions) and
      `source_count` 92,566 with `--expected-count 92566`.
- [ ] Manifest exists beside the snapshot with per-partition counts/checksums.
- [ ] `--apply` report has `matched: true`, `written` == source count.
- [ ] `--verify` exits 0 from the snapshot and reports identical checksums.
- [ ] Rollback commands reviewed and `pg_dump` backup retained.
