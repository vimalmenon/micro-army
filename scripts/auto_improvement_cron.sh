#!/bin/bash
# Auto-create improvement proposals from agent self-improvement reviews
# Runs at 2:30 AM HKT (18:30 UTC) - 30 minutes after daily digest

POD=$(kubectl get pods -n microservices -l app=hestia -o jsonpath='{.items[0].metadata.name}' 2>/dev/null)
if [ -z "$POD" ]; then
    echo "No Hestia pod found" >&2
    exit 1
fi

kubectl exec -n microservices $POD -- python3 /app/scripts/auto_improvement_proposals.py >> /var/log/auto_improvement_proposals.log 2>&1
