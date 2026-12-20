# COM-4689: Mnemosyne SQLite stalls on NFS

## Incident evidence

Mnemosyne runs as a single writer, but its `mnemosyne-data` PVC uses the
`nfs-client` storage class. Measurements through `http://192.168.10.200` with
`Host: mnemosyne.homelab.local`:

| Endpoint | Observed latency |
| --- | --- |
| `/readyz` | 25 sequential requests: 0.017 s min, 0.069 s median, 12.087 s max; 6 responses over 1 s and 8 requests timed out at the 12 s client limit |
| `/livez` | 10 requests: 0.008 s min, 0.025 s median, 0.033 s max |
| `/health` | 3.5 s; opens SQLite and counts rows |

An idle in-pod SQLite connect plus `SELECT 1` took 1–7 ms. Stalls coincided
with grooming write bursts, while `/livez` remained fast.

## Root cause

NFS POSIX lock round-trips and SQLite WAL checkpoints on the `nfs-client` PVC
are the likely storage bottleneck. The old `/readyz` opened a normal application
connection (including `PRAGMA journal_mode=WAL`) in AnyIO's shared 40-thread
sync endpoint pool. During write bursts, stalled SQLite calls could occupy the
pool and leave readiness probes waiting multiple seconds for a thread, even
after SQLite became available again. The async, database-free `/livez` stayed
responsive (20–170 ms in earlier observations; at most 33 ms in the ingress
sample), indicating that the event loop wasn't the bottleneck.

## Mitigations tried and evaluated

- **Implemented:** `/readyz` runs a fresh SQLite ping on a dedicated two-worker
  executor, outside the event loop and the shared sync pool. The ping uses a
  500 ms SQLite busy timeout and `SELECT 1` without schema, journal-mode, or
  other application connection setup. An 0.8 s wait covers both executor
  queueing and execution; timeout or SQLite failure returns `503`. This targets
  ingress p99 below 1 s, pending live verification. The wait does not interrupt
  a running NFS call: if both workers remain blocked, probes still time out.
- **Rejected:** `synchronous=OFF` sacrifices durability.
- **Rejected:** `locking_mode=EXCLUSIVE` is unsafe with per-request connections:
  concurrent connections in the same process can hit `SQLITE_BUSY`. It would
  require a separate single-shared-connection refactor.
- **Follow-up only:** tuning `wal_autocheckpoint` or using `PASSIVE` checkpoints
  may change when the cost is paid; neither has been shown to fix these stalls.
  Application connection pragmas remain unchanged.

## Durable fix plan

Move `mnemosyne-data` off NFS to node-local storage. This change is not applied
here: the manifests live in the separate `homelab-army` repository.

1. Provision a replacement PVC using `storageClassName: local-path` in
   `services/mnemosyne/pvc.yaml`; an existing bound PVC cannot change storage
   classes in place. Keep the old claim for rollback. Use the deployment's
   existing node affinity pin and `Recreate` strategy to keep one writer on the
   node that owns the volume.
2. Pause writes and scheduled backups, take a consistent SQLite backup, restore
   it onto the local volume, and check integrity before switching the
   deployment to the new claim. Update `cronjob-backup.yaml` and the
   `homelab-backup` tar job to read from the local disk on that node while
   preserving an off-node backup destination.
3. Verify pod placement and the bound PVC's storage class. Check SQLite
   integrity and issue counts, confirm writes survive a pod restart, and run a
   backup and test restore. Repeat the ingress probes during a grooming burst
   with enough samples to measure p99. Track both latency (target `/readyz` p99
   below 1 s) and `503` counts, with `/livez` as a control. Confirm that
   `/health` and normal writes no longer exhibit the storage stalls.

**Rollback:** Stop writes and switch the deployment and backup jobs back to the
retained NFS claim. If writes reached the local volume after cutover, first
restore a consistent backup of the local database to NFS to preserve those
writes. Verify integrity, readiness, and backups before resuming writes. Keep
the bounded readiness probe in place independently of the storage rollback.
