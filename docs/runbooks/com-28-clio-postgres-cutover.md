# COM-28: Clio PostgreSQL Backend Cutover

This runbook documents the migration of clio from DynamoDB to PostgreSQL backend.

## Architecture

### Phase 1: Dual-Write Mode (Current)
- Clio writes to **both** DynamoDB and PostgreSQL
- Reads come from the primary backend (configurable via `CLIO_BACKEND`)
- Allows data synchronization between backends during migration
- Secondary backend failures are logged but don't fail the operation

### Phase 2: PostgreSQL Primary
- Switch `CLIO_BACKEND=postgres`
- Reads and writes go to PostgreSQL
- DynamoDB becomes read-only for verification/rollback

### Phase 3: DynamoDB Decommission
- Remove DynamoDB configuration and credentials
- Clio uses PostgreSQL exclusively

## Configuration

### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `CLIO_BACKEND` | Primary backend: `dynamo` or `postgres` | `dynamo` |
| `CLIO_DUAL_WRITE` | Enable dual-write mode: `true` or `false` | `false` |
| `CLIO_DATABASE_URL` | PostgreSQL connection URL | (required for postgres) |
| `CLIO_PG_TABLE` | PostgreSQL table name | `vimal` |
| `AWS_ACCESS_KEY_ID` | AWS credentials (for DynamoDB) | - |
| `AWS_SECRET_ACCESS_KEY` | AWS credentials (for DynamoDB) | - |
| `DYNAMO_TABLE` | DynamoDB table name | `vimal` |

### Dual-Write Mode

Enable dual-write by setting:
```bash
CLIO_DUAL_WRITE=true
CLIO_BACKEND=dynamo  # or postgres
CLIO_DATABASE_URL=postgresql://clio:password@clio-postgres:5432/clio
```

In dual-write mode:
- Writes go to **both** backends
- Reads come from `CLIO_BACKEND` (primary)
- Secondary backend failures are logged but don't fail operations

## Kubernetes Deployment

### PostgreSQL Infrastructure

The PostgreSQL instance is deployed as a StatefulSet in the `microservices` namespace:

```bash
# Deploy PostgreSQL
kubectl apply -f services/clio/postgres-statefulset.yaml
kubectl apply -f services/clio/postgres-service.yaml
kubectl apply -f services/clio/pvc-postgres.yaml
```

### Secrets

Create the PostgreSQL credentials secret:

```bash
# Create secret with database URL
kubectl create secret generic clio-postgres-credentials \
  --namespace=microservices \
  --from-literal=password='<postgres-password>' \
  --from-literal=database_url='postgresql://clio:<postgres-password>@clio-postgres:5432/clio'
```

### Cutover Steps

#### Step 1: Deploy PostgreSQL Infrastructure
```bash
cd ~/code/completeautomate/homelab-army
kubectl apply -k services/clio/
```

#### Step 2: Run Initial Migration (COM-27)
```bash
# From micro-army repo
cd services/clio
python scripts/migrate_dynamo_to_postgres.py --apply
```

#### Step 3: Enable Dual-Write Mode
Update the clio deployment:
```bash
kubectl set env deployment/clio \
  --namespace=microservices \
  CLIO_DUAL_WRITE=true \
  CLIO_BACKEND=dynamo
```

Monitor logs for dual-write errors:
```bash
kubectl logs -l app=clio -n microservices -f | grep "Dual-write"
```

#### Step 4: Verify Data Parity
Run verification queries to compare DynamoDB and PostgreSQL:
```bash
# Count items in both backends
python scripts/migrate_dynamo_to_postgres.py --verify
```

#### Step 5: Switch to PostgreSQL Primary
Once data parity is verified:
```bash
kubectl set env deployment/clio \
  --namespace=microservices \
  CLIO_BACKEND=postgres
```

Monitor application logs for any read errors.

#### Step 6: Disable Dual-Write
After confirming PostgreSQL reads work correctly:
```bash
kubectl set env deployment/clio \
  --namespace=microservices \
  CLIO_DUAL_WRITE=false
```

#### Step 7: Remove DynamoDB Configuration (Optional)
After a stabilization period:
```bash
# Remove AWS credentials from deployment
kubectl patch deployment clio -n microservices --type=json \
  -p='[{"op": "remove", "path": "/spec/template/spec/containers/0/env/2"}]' \
  -p='[{"op": "remove", "path": "/spec/template/spec/containers/0/env/2"}]'
```

## Rollback Plan

If issues arise after switching to PostgreSQL:

1. **Switch back to DynamoDB primary:**
   ```bash
   kubectl set env deployment/clio \
     --namespace=microservices \
     CLIO_BACKEND=dynamo
   ```

2. **Re-enable dual-write if needed:**
   ```bash
   kubectl set env deployment/clio \
     --namespace=microservices \
     CLIO_DUAL_WRITE=true
   ```

3. **Investigate PostgreSQL issues:**
   ```bash
   kubectl logs -l app=clio-postgres -n microservices
   kubectl exec -it clio-postgres-0 -n microservices -- psql -U clio -d clio
   ```

## Monitoring

### Health Checks
- Clio health endpoint: `/health`
- PostgreSQL readiness: `pg_isready -U clio -d clio`

### Metrics
- Prometheus metrics available at `/metrics`
- Monitor dual-write failure logs: `kubectl logs -l app=clio | grep "Dual-write"`

### Alerts
Set up alerts for:
- Dual-write failures (secondary backend errors)
- PostgreSQL connection failures
- High latency on read operations

## Testing

### Local Testing
```bash
# Test dual-write mode locally
export CLIO_DUAL_WRITE=true
export CLIO_BACKEND=dynamo
export CLIO_DATABASE_URL=postgresql://clio:password@localhost:5432/clio
python -m uvicorn services.clio.src.main:app --reload
```

### Integration Testing
```bash
# Run clio tests
cd services/clio
PYTHONPATH=src:../.. python -m pytest tests/ -v
```

## References

- COM-26: PostgreSQL KV store implementation
- COM-27: DynamoDB to PostgreSQL migration ETL
- COM-28: Dual-write and cutover (this document)
