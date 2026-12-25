# Grafana Dashboard Grooming - Code Analyst Perspective

## Overview

Code Analyst grooming focuses on **instrumentation, code changes, and metrics exposure**. The Code Analyst perspective ensures all services are properly instrumented and exposing the right metrics for monitoring.

## Grooming Process

### 1. Service Instrumentation Audit

Every microservice should have:

- ✅ **Prometheus client library** imported
- ✅ **/metrics endpoint** exposed
- ✅ **HTTP metrics** (requests, latency, errors)
- ✅ **Business metrics** (service-specific counters/gauges)
- ✅ **Error tracking** (errors by type, error rate)

### 2. Required Metrics per Service

**HTTP/API Services (Hestia, Pythia API, etc.):**

```python
from prometheus_client import Counter, Histogram, Gauge

# Request metrics
http_requests_total = Counter(
    'http_requests_total',
    'Total HTTP requests',
    ['method', 'endpoint', 'status']
)

http_request_duration_seconds = Histogram(
    'http_request_duration_seconds',
    'HTTP request duration',
    ['method', 'endpoint'],
    buckets=[0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0]
)

http_requests_in_progress = Gauge(
    'http_requests_in_progress',
    'HTTP requests in progress',
    ['method']
)
```

**Database Services (Mnemosyne, etc.):**

```python
# Database metrics
db_queries_total = Counter(
    'db_queries_total',
    'Total database queries',
    ['operation', 'table']
)

db_query_duration_seconds = Histogram(
    'db_query_duration_seconds',
    'Database query duration',
    ['operation', 'table']
)

db_connections_active = Gauge(
    'db_connections_active',
    'Active database connections'
)
```

**Cache Services:**

```python
# Cache metrics
cache_hits_total = Counter(
    'cache_hits_total',
    'Total cache hits',
    ['cache_name']
)

cache_misses_total = Counter(
    'cache_misses_total',
    'Total cache misses',
    ['cache_name']
)

cache_hit_ratio = Gauge(
    'cache_hit_ratio',
    'Cache hit ratio'
)
```

**RAG/AI Services:**

```python
# RAG metrics
rag_queries_total = Counter(
    'rag_queries_total',
    'Total RAG queries',
    ['operation', 'model']
)

rag_query_duration_seconds = Histogram(
    'rag_query_duration_seconds',
    'RAG query duration',
    ['operation', 'model']
)

llm_tokens_total = Counter(
    'llm_tokens_total',
    'Total LLM tokens used',
    ['type', 'model']  # type: input/output
)

rag_cache_hits_total = Counter(
    'rag_cache_hits_total',
    'RAG cache hits'
)
```

### 3. FastAPI Integration

Add Prometheus middleware to FastAPI apps:

```python
from fastapi import FastAPI
from prometheus_fastapi_instrumentator import Instrumentator

app = FastAPI()

# Add Prometheus instrumentation
Instrumentator().instrument(app).expose(app, endpoint="/metrics")
```

**Install dependency:**
```bash
pip install prometheus-fastapi-instrumentator
```

### 4. Expose /metrics Endpoint

Ensure the service exposes metrics at `/metrics`:

```python
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from fastapi import Response

@app.get("/metrics")
async def metrics():
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
```

### 5. Kubernetes ServiceMonitor

Create ServiceMonitor for automatic discovery:

```yaml
apiVersion: monitoring.coreos.com/v1
kind: ServiceMonitor
metadata:
  name: hestia
  namespace: microservices
  labels:
    release: prometheus
spec:
  selector:
    matchLabels:
      app: hestia
  endpoints:
  - port: http
    path: /metrics
    interval: 15s
```

## Grooming Checklist

Run the Code Analyst grooming script:
```bash
python3 /home/hermes/.hermes/cron/grafana-code-grooming.py
```

Review the report at:
```
/home/hermes/.hermes/cron/output/grafana-code-grooming/<timestamp>.md
```

### Questions to Ask During Grooming

1. **Does every critical service have Prometheus instrumentation?**
   - Check for `from prometheus_client import ...`

2. **Does every service expose /metrics?**
   - Test: `curl http://<service>:<port>/metrics`

3. **Are HTTP metrics tracked?**
   - Request count, latency histogram, error rate

4. **Are business-specific metrics defined?**
   - Service-specific counters/gauges

5. **Are there ServiceMonitors for automatic discovery?**
   - Check `kubectl get servicemonitors -n <namespace>`

6. **Do metrics have proper labels?**
   - Labels should be low-cardinality (method, endpoint, status)
   - Avoid high-cardinality labels (user_id, request_id)

## Common Issues

### Issue: No /metrics endpoint

**Symptom:** Prometheus can't scrape the service

**Fix:**
```python
# Add to main.py
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from fastapi import Response

@app.get("/metrics")
async def metrics():
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
```

### Issue: High-cardinality labels

**Symptom:** Prometheus memory usage grows rapidly

**Fix:** Remove labels like `user_id`, `request_id`, `session_id`. Use low-cardinality labels only:
- ✅ `method`, `endpoint`, `status`
- ❌ `user_id`, `request_id`, `ip_address`

### Issue: Missing error tracking

**Symptom:** Can't see error rates in dashboards

**Fix:** Add error counter:
```python
http_errors_total = Counter(
    'http_errors_total',
    'Total HTTP errors',
    ['method', 'endpoint', 'status']
)

# In error handler
http_errors_total.labels(method=method, endpoint=endpoint, status=status).inc()
```

## Implementation Plan

### Phase 1: Basic Instrumentation (Week 1)

1. Add `prometheus_client` to all critical services
2. Expose `/metrics` endpoint
3. Add HTTP metrics (requests, latency, errors)
4. Create ServiceMonitors

### Phase 2: Business Metrics (Week 2)

1. Add service-specific business metrics
2. Add error tracking by type
3. Add cache/database metrics
4. Test metrics in Prometheus

### Phase 3: Dashboards & Docs (Week 3)

1. Create Grafana dashboards for all services
2. Document all metrics in wiki
3. Define alerting thresholds
4. Add metrics to CI/CD checks

## CI/CD Integration

Add metrics checks to CI:

```yaml
# .github/workflows/metrics-check.yml
- name: Check for /metrics endpoint
  run: |
    if ! grep -r "/metrics" services/*/src; then
      echo "ERROR: Service missing /metrics endpoint"
      exit 1
    fi

- name: Check for Prometheus imports
  run: |
    if ! grep -r "from prometheus_client" services/*/src; then
      echo "WARNING: Service missing Prometheus instrumentation"
    fi
```

## Output

The Code Analyst report includes:

- **Service instrumentation status** (which services have metrics)
- **Instrumentation gaps** (what's missing)
- **Dashboard coverage** (which services have dashboards)
- **Recommendations** (prioritized list of code changes)
- **Implementation plan** (phased approach)

## Integration with Story Grooming

When grooming stories, check if they require instrumentation:

- **New service?** → Add Prometheus instrumentation story
- **New API endpoint?** → Verify HTTP metrics cover it
- **Database change?** → Add database query metrics
- **Cache implementation?** → Add cache hit/miss metrics
- **Error handling change?** → Update error tracking metrics

## Epic Hierarchy Rule

**Critical:** An epic (story with `epic` or `split-epic` label) can only contain stories, not other epics.

When creating epics during grooming:
- ✅ Create stories under the epic
- ❌ Do not create sub-epics under an epic

The validator enforces this with `epic_cannot_have_epic_child` violation. If you need hierarchical grouping, create multiple top-level epics instead of nesting epics.

**Example:**
```
✅ Correct:
- Epic: "Monitoring Infrastructure" (label: epic)
  - Story: "Add Prometheus instrumentation to Hestia"
  - Story: "Create Grafana dashboard for API metrics"
  - Story: "Set up alerting rules for SLA violations"

❌ Incorrect:
- Epic: "Monitoring Infrastructure" (label: epic)
  - Epic: "Prometheus Setup" (label: epic)  ← VIOLATION
    - Story: "Add Prometheus instrumentation to Hestia"
```

See [Story Structure](./story-structure.md) for validator details.

## References

- [Story Structure](./story-structure.md)
- [Product Decisions](./product-decisions.md)
- [Grafana Dashboard Self-Improvement](./grafana-self-improvement.md)
- [PO Grooming Guide](./grafana-grooming-po.md)
