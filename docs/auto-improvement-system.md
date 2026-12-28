# Auto-Improvement Proposal System

## Overview

The auto-improvement system automatically creates improvement proposals from agent self-improvement reviews. This closes the feedback loop: agents analyze their own performance, generate suggestions, and those suggestions become trackable improvement proposals that you can review, approve, and convert into epics/stories.

## Flow

1. **Daily Digest (2:00 AM HKT)** - Agents analyze their performance and generate suggestions
2. **Auto-Proposal Creation (2:30 AM HKT)** - Script reads suggestions and creates improvement proposals
3. **Human Review** - You review proposals at `/work/improvements`
4. **Approval & Conversion** - You approve and convert to epics/stories

## Components

### 1. Daily Digest (`agent_self_improvement_daily.py`)

Runs at 2:00 AM HKT via cron. Analyzes agent outcomes and generates suggestions:
- Success rate analysis
- Outcome quality metrics
- Lesson extraction
- Objective review

Suggestions are stored in Clio under `agent-self-improvement-reviews`.

### 2. Auto-Proposal Script (`auto_improvement_proposals.py`)

Runs at 2:30 AM HKT via cron. Reads recent reviews from Clio and creates improvement proposals:
- Deduplicates by checking existing proposals
- Maps suggestion areas to categories (prompt-engineering, skill-improvement, data-quality, etc.)
- Sets priority based on metrics (high/medium/low)
- Creates proposals with full context and evidence

### 3. Improvement Tracking System

Backend API and UI for managing proposals:
- **Backend**: Hestia service (`/api/v1/improvements`)
- **Storage**: Clio (improvements table)
- **UI**: Admin dashboard at `/work/improvements`
- **Workflow**: proposed → approved/rejected/delayed → converted

## Priority Mapping

- **High**: Critical issues (no outcomes, success rate < 50%, quality < 30%)
- **Medium**: Moderate issues (success rate < 70%, no feedback)
- **Low**: Minor suggestions

## Category Mapping

- `prompt-engineering` - Prompt improvements
- `skill-improvement` - Skill enhancements
- `data-quality` - Data capture issues
- `process-improvement` - Process/workflow changes
- `general-improvement` - Other suggestions

## Cron Jobs

```bash
# Daily digest (2:00 AM HKT / 18:00 UTC)
0 18 * * * kubectl exec -n microservices deploy/hestia -- python3 -m src.agent_self_improvement_daily

# Auto-proposal creation (2:30 AM HKT / 18:30 UTC)
30 18 * * * /home/hermes/micro-army/scripts/auto_improvement_cron.sh
```

## Files

- `/home/hermes/micro-army/scripts/auto_improvement_proposals.py` - Main script
- `/home/hermes/micro-army/scripts/auto_improvement_cron.sh` - Cron wrapper
- `/home/hermes/micro-army/services/hestia/src/improvement_models.py` - Data models
- `/home/hermes/micro-army/services/hestia/src/improvements.py` - Storage layer
- `/home/hermes/micro-army/services/hestia/src/agent_self_improvement_daily.py` - Daily digest

## Testing

Run the script manually:
```bash
kubectl exec -n microservices deploy/hestia -- python3 /app/scripts/auto_improvement_proposals.py
```

Check created improvements:
```bash
kubectl exec -n microservices deploy/hestia -- python3 -c "
import sys
sys.path.insert(0, '/app/src')
from improvements import list_improvements
import asyncio

async def check():
    items, total = await list_improvements(limit=10)
    print(f'Total: {total}')
    for imp in items:
        print(f'  - {imp.title[:60]} ({imp.proposer}, {imp.priority})')

asyncio.run(check())
"
```

## Current Status

✅ Backend API deployed
✅ Frontend UI deployed
✅ Auto-proposal script created and tested
✅ Cron jobs configured
✅ 18 initial proposals created from agent reviews

## Next Steps

1. Review the 18 auto-generated proposals at `/work/improvements`
2. Approve high-priority proposals
3. Convert approved proposals to epics/stories
4. Monitor daily proposal creation
5. Refine priority/category mapping based on usage
