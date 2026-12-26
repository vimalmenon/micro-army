# Clio — PostgreSQL KV Store

**Muse of History**

In Greek mythology, Clio (Κλειώ) is the Muse of History — keeper of records, chronicler of all that has come before. She is often depicted with a scroll or a chest of books.

**Why Clio?**

This microservice is the single source of truth for all data in the micro-army ecosystem. It owns the `vimal` PostgreSQL table using the `CA#` partition convention for single-table design. Like Clio preserving history, this service stores and retrieves every record.

**Domain:** Data persistence & retrieval
**Dependencies:** PostgreSQL
**Consumed by:** All other microservices

## API documentation

Clio is cluster-internal. Forward its port, then open [Swagger UI](http://localhost:8000/docs#/):

```bash
kubectl -n microservices port-forward service/clio 8000:8000
```

## PostgreSQL backend

Clio runs on PostgreSQL. The `CLIO_DATABASE_URL` environment variable (from the `clio-postgres-credentials` secret) provides the connection string. The `vimal` table uses this schema:

```sql
CREATE TABLE IF NOT EXISTS vimal (
  app TEXT NOT NULL,
  id TEXT NOT NULL,
  data JSONB NOT NULL DEFAULT '{}'::jsonb,
  PRIMARY KEY (app, id)
);
```

`CLIO_PG_TABLE` overrides the default table name (`vimal`). The pg_store implements `get_item`, `put_item`, `update_item`, `delete_item`, `query` and `scan`, including Dynamo-style condition/update expressions for backward compatibility.

## Migration from DynamoDB

Clio was migrated from DynamoDB to PostgreSQL in COM-26/COM-27/COM-28/COM-29. The migration path was:

1. **COM-26**: PostgreSQL KV store backend implementation
2. **COM-27**: DynamoDB to PostgreSQL migration ETL script
3. **COM-28**: Dual-write mode for safe cutover
4. **COM-29**: DynamoDB retirement and AWS dependency removal

The `scripts/migrate_dynamo_to_postgres.py` script can still be used for verification or rollback if needed.

## Configuration

| Variable | Description | Default |
|----------|-------------|---------|
| `CLIO_BACKEND` | Storage backend (postgres only) | `postgres` |
| `CLIO_DATABASE_URL` | PostgreSQL connection URL | (required) |
| `CLIO_PG_TABLE` | PostgreSQL table name | `vimal` |
| `SERVICE_PORT` | HTTP port | `8000` |

## Health checks

- `/health` — liveness probe
- `/ready` — readiness probe (checks PostgreSQL connectivity)
