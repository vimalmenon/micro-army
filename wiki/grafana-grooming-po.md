# Grafana Dashboard Grooming - Product Owner Perspective

## Overview

Product Owner grooming focuses on **business metrics, SLAs/SLOs, and user experience**. The PO perspective ensures we're tracking what matters to users and the business, not just infrastructure health.

## Grooming Process

### 1. Identify Business-Critical Areas

Review these areas and ensure each has dashboard coverage:

| Area | Priority | What to Track |
|------|----------|---------------|
| **API Performance** | HIGH | Latency (p50/p95/p99), request rate, error rate |
| **Error Tracking** | HIGH | 5xx errors, 4xx errors, error rate by endpoint |
| **Database Health** | HIGH | Connection count, query latency, cache hit ratio |
| **Cache Performance** | MEDIUM | Hit rate, memory usage, eviction rate |
| **Ingress Traffic** | MEDIUM | Request rate by service, latency, bandwidth |
| **System Resources** | MEDIUM | CPU, memory, disk utilization |
| **Kubernetes Health** | LOW | Pod status, restarts, resource requests vs limits |

### 2. Define SLAs/SLOs

For each critical service, define formal SLAs:

**Example SLAs:**
- **API Latency:** p95 < 500ms, p99 < 2s
- **Error Rate:** < 1% of requests return 5xx
- **Database Availability:** > 99.9% uptime
- **Cache Hit Rate:** > 90% for read-heavy workloads
- **API Availability:** > 99.5% uptime

**Action:** Add SLA definitions to this wiki and create Grafana alerting rules for violations.

### 3. User Experience Metrics

Track metrics that directly impact users:

- **Page load time** (if applicable)
- **API response time by endpoint** (identify slow endpoints)
- **Error rate by user journey** (which flows are broken?)
- **Active users / sessions** (usage patterns)
- **Feature adoption** (which features are used?)

### 4. Business Value Metrics

Track metrics that show business value:

- **Revenue-impacting metrics** (if applicable)
- **Cost per request** (infrastructure cost efficiency)
- **Resource utilization trends** (capacity planning)
- **Growth metrics** (user growth, request growth)

## Grooming Checklist

Run the PO grooming script:
```bash
python3 /home/hermes/.hermes/cron/grafana-po-grooming.py
```

Review the report at:
```
/home/hermes/.hermes/cron/output/grafana-po-grooming/<timestamp>.md
```

### Questions to Ask During Grooming

1. **Do we have dashboards for all HIGH-priority business areas?**
   - API performance, error tracking, database health

2. **Are SLAs defined for critical services?**
   - If not, define them and add to wiki

3. **Do we track user-facing metrics?**
   - Not just infrastructure health, but actual user experience

4. **Are there gaps between available metrics and dashboard coverage?**
   - If metrics exist but no dashboard, create one

5. **Do we have alerting rules for SLA violations?**
   - Alerts should fire before users notice problems

## Output

The PO grooming report includes:

- **Business metrics coverage** (which areas have dashboards)
- **SLA/SLO gaps** (missing SLA definitions)
- **Recommendations** (prioritized list of actions)
- **Next steps** (what to do next)

## Integration with Story Grooming

When grooming stories, check if they impact monitored areas:

- **New API endpoint?** → Add to API performance dashboard
- **Database schema change?** → Verify database health dashboard still works
- **Cache implementation?** → Add cache performance metrics
- **New service?** → Create service-specific dashboard

## Epic Hierarchy Rule

**Critical:** An epic (story with `epic` or `split-epic` label) can only contain stories, not other epics.

When creating epics during grooming:
- ✅ Create stories under the epic
- ❌ Do not create sub-epics under an epic

The validator enforces this with `epic_cannot_have_epic_child` violation. If you need hierarchical grouping, create multiple top-level epics instead of nesting epics.

**Example:**
```
✅ Correct:
- Epic: "User Authentication" (label: epic)
  - Story: "Implement OAuth2 flow"
  - Story: "Add MFA support"
  - Story: "Write integration tests"

❌ Incorrect:
- Epic: "User Authentication" (label: epic)
  - Epic: "OAuth2 Implementation" (label: epic)  ← VIOLATION
    - Story: "Implement OAuth2 flow"
```

See [Story Structure](./story-structure.md) for validator details.

## References

- [Story Structure](./story-structure.md)
- [Product Decisions](./product-decisions.md)
- [Grafana Dashboard Self-Improvement](./grafana-self-improvement.md)
