# COM-43: Daily self-improvement cron job

The `agent-self-improvement-daily` Kubernetes CronJob runs every day at **02:00 HKT** and calls Hestia's internal endpoint:

```
POST /api/v1/internal/agent-self-improvement/daily
```

## What it does

For every enabled agent it:

1. Runs the existing lessons digest (`agent_lessons_digest`) to analyze recent
   outcomes, extract lessons, and update agent knowledge (versioned lesson sets).
2. Reviews the agent's effective objectives (`agent_objectives`).
3. Computes performance metrics from recent outcomes:
   - `success_rate` (positive feedback / total feedback)
   - `outcome_quality` (weighted outcome quality, 0..1)
   - verified/positive/negative outcome counts.
4. Suggests improvements to skills/prompts/objectives and stores a
   per-agent review document in Clio (`agent-self-improvement-reviews`).

All steps fail soft: a failed digest, objective read, outcome read or review
save is logged and never stops other agents.

## Configuration

### Schedule

Edit `spec.schedule` (and `spec.timeZone`) on
`services/hestia/cronjob-agent-self-improvement.yaml` in `homelab-army`
(or patch it via a kustomize overlay). Default: `0 2 * * *` in
`Asia/Hong_Kong`.

### Agents to process

Edit the `AGENTS` key in `services/hestia/configmap-agent-self-improvement.yaml`
(comma-separated agent ids, e.g. `oracle,product-owner,code-analyst`).
Empty `AGENTS` processes **all enabled agents** from the role catalog.

The CronJob reads `AGENTS` from the ConfigMap as `AGENT_LIST` and builds the
JSON request body (`{"agents": [...], ...}`) automatically.

You can also call the endpoint directly with an explicit list:

```bash
curl -X POST -H "X-API-Key: $HESTIA_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"agents": ["oracle", "product-owner"], "max_lessons": 3, "dry_run": false}' \
  http://hestia.microservices.svc.cluster.local:8000/api/v1/internal/agent-self-improvement/daily
```

Or configure the server-side default with the `AGENT_SELF_IMPROVEMENT_AGENTS`
environment variable (comma-separated; overrides the all-agents default when
no request agents are passed).

## Output

```json
{
  "generated_at": "...",
  "processed": 2,
  "changed": 1,
  "dry_run": false,
  "error": null,
  "agents": [
    {
      "agent_id": "oracle",
      "digest": {"changed": true, "added_count": 1, "version": 2, "error": null},
      "objectives_review": {"status": "ok", "count": 2, "objectives": ["..."], "source": "role_default"},
      "performance_metrics": {"success_rate": 0.8, "outcome_quality": 0.7, "total_outcomes": 5},
      "suggestions": [{"area": "knowledge", "suggestion": "..."}],
      "review_stored": true
    }
  ]
}
```

The Horae registry mirrors this job as `agent-self-improvement-daily`
(`0 2 * * *`, `Asia/Hong_Kong`, target `agent_self_improvement_daily`).
