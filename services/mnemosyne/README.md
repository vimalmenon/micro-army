# Mnemosyne

**NFS-backed issue store**

Mnemosyne replaces Linear as the micro-army issue store. It uses SQLite with a
single-writer deployment model and persists its database on an NFS volume.

## Storage

Durable data is stored at:

```text
/data/mnemosyne.db
```

The path is backed by a `ReadWriteMany` `nfs-client` PVC. The container is
stateless and rebuildable; no state is stored in the container beyond the
mounted volume.

SQLite single-writer operation is enforced by deployment topology:

- Recreate deployment strategy
- One replica
- No HPA

SQLite WAL relies on locking behaviour that NFS may not safely provide. If WAL
proves unsafe on the real mount, fall back to `journal_mode=DELETE`.
NFS lock and checkpoint stalls can still delay database operations, even with a
single writer. See [COM-4689: SQLite stalls on NFS](../../docs/reviews/COM-4689-sqlite-nfs-stalls.md)
for the incident evidence and the proposed move to local storage.

## Schema

The database contains:

- `issues`
- `issue_comments`
- `issue_history`
- `issue_labels`, a join table for issue labels

The labels JSON column was deliberately dropped in favour of the `issue_labels`
join table (single source of truth).

## Health endpoints

`GET /livez` checks that the service responds without touching SQLite.
`GET /readyz` runs a lightweight SQLite ping asynchronously on dedicated
workers. It returns `503` if the probe fails or exceeds its 0.8-second wait
budget, without waiting for a stalled NFS operation to finish.

`GET /health` returns:

- `service`
- `status`
- `sqlite_path`
- `wal_mode`
- `counts` for issues, comments, history, and labels

If an ingress is ever added, gate `sqlite_path` behind a debug flag or admin
authorization.

## Persistence smoke check

```bash
kubectl -n microservices exec deploy/mnemosyne -- python3 -c "import sqlite3; c=sqlite3.connect('/data/mnemosyne.db'); c.execute('INSERT INTO issues (id,title) VALUES (?,?)', ('smoke-restart','Persistence smoke check')); c.commit(); c.close()"

kubectl -n microservices rollout restart deployment/mnemosyne
kubectl -n microservices rollout status deployment/mnemosyne

kubectl -n microservices port-forward service/mnemosyne 8000:8000
curl http://localhost:8000/health
```

Confirm that the health response still reports the inserted issue in
`counts.issues` after the restart.
