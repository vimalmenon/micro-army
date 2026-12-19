# COM-1648 — Route List Drift and Product Owner Screen Mismatch

## Summary

Hestia lists Product Owner frontend routes and API endpoints in two places:

- [`services/hestia/src/feature_catalog.py`](../../services/hestia/src/feature_catalog.py): `FEATURE_ROUTES['product-owner']` and `FEATURE_API_ENDPOINTS['product-owner']`.
- [`services/hestia/src/product_management_map.py`](../../services/hestia/src/product_management_map.py): `PRODUCT_OWNER_FRONTEND_ROUTES` and `PRODUCT_OWNER_API_ENDPOINTS`.

## Findings

### 1. Reported `/traceability` omission

`product_management_map.py` was reported to omit `/traceability` relative to `feature_catalog.py`. On `main` at `47af6ce`, both frontend lists contain `/product-owner/traceability`, and the computed frontend set difference is empty in both directions. Both API lists also contain `GET /po/traceability`, so the traceability-specific API difference is empty. The full API lists are not identical: the management map lists 23 additional endpoints.

The reported omission appears resolved at this snapshot, but maintaining duplicate route lists still risks drift.

### 2. Screen-to-route mismatch

The five Product Owner screens inventoried in COM-1644 do not cover all eight routes listed in both backend frontend-route registries.

| COM-1644 inventory | Route | Role |
| --- | --- | --- |
| `CreateStoryPage` | `/product-owner/create` | Inventoried screen |
| `BacklogPage` | `/product-owner/backlog` | Inventoried screen |
| `ReadinessPage` | `/product-owner/readiness` | Inventoried screen |
| `RoadmapPage` | `/product-owner/roadmap` | Inventoried screen |
| `TraceabilityPage` | `/product-owner/traceability` | Inventoried screen |
| Not inventoried | `/product-owner/overview` | Default redirect target and navigation landing wrapper |
| Not inventoried | `/product-owner/focus` | Product Owner page |
| Not inventoried | `/product-owner/coverage` | Additional listed route |

Both registries include `overview`, `focus`, and `coverage`. The mismatch is between the screen inventory and the registered frontend routes, not between the two backend frontend-route lists.

### 3. Recommendation

Create a follow-up story to establish one canonical Product Owner route and screen registry, consumed or validated by `feature_catalog.py` and `product_management_map.py`. Record which routes are inventoried screens versus wrappers or other routes, and add a test asserting that both modules' frontend route sets match the canonical registry. Replace the duplicate hand-edited lists rather than relying on manual synchronization.
