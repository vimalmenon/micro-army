# COM-1281 — Pythia stage and analytics data gap report (COM-135 / COM-138)

## Scope and method

Reviewed Pythia models, routes, Clio persistence, collectors, and tests, plus Hestia proxies and analytics, on `vimalmenon/micro-army` main (`be7ad4d`). Compared those contracts with admin routes, pages, clients, types, and tests on `vimalmenon/web` main (`fbebcdf`). This is a docs-only review for the COM-135 Kanban pipeline and COM-138 analytics dashboard. The prior focused runs passed 13 Pythia tests and 13 web tests; commands and results are in [Evidence](#evidence). No code or tests changed.

## Exposure verdict

**Stage data exposure in Pythia is CONFIRMED (not unconfirmed).** Pythia stores each lead's `state`, persists changes with timestamped history via `store.update_lead_state`, lists lead states via `GET /leads` and work-in-progress (WIP) counts via `GET /leads/stage-count`, and mutates state via `PATCH /leads/{lead_id}`. Tests cover stage counts, mutation persistence, and count changes after a lead moves. What is missing is a public stage metadata contract, not stage data itself.

**Analytics verdict:** Pythia exposes lead-level `score`, `factors`, `source`, `urgency`, `state`, `seen_at`, `enriched_at`, `history`, and `url`, but no analytics aggregation endpoint. Hestia's admin-only `GET /api/v1/analytics` supplies leads per month, `response_time_ms`, `lead_response_time_hours`, `portfolio_value`, and `portfolio_currency`. The admin client can fetch it, but the analytics page and route are absent.

## What Pythia exposes today

### Models

| File/symbol | Contract |
| --- | --- |
| `services/pythia/src/models.py:RawItem` | `source`, `url`, `title`, `body`, `collected_at`. |
| `services/pythia/src/models.py:StateTransition` | `state` and `at`. |
| `services/pythia/src/models.py:ScoredLead` | Source and content (`source`, `url`, `title`, `body`), scoring context (`score`, `pain_point`, `fit_reason`, `angle`, `urgency`), `state` defaulting to `discovery`, `seen_at`, `history: list[StateTransition]`, and enrichment (`company`, `website`, `linkedin`, `contact_name`, `contact_email`, `recent_news`, `tech_stack`, `funding`, `budget_min`, `budget_max`, `budget_confidence`, `enriched_at`). |
| `services/pythia/src/models.py:ScoredLeadResponse` | Exposes the scored lead fields above except `body`, plus `id` and `factors`. |
| `services/pythia/src/models.py:LeadStateUpdate` | `state: str`, with no allowed-stage validator. |

The lead models expose `url`, not `source_url`, and have no stage order, stage label, or message metrics fields.

### Endpoints

| Route or helper | File/symbol | Behavior |
| --- | --- | --- |
| Stage vocabulary and counting | `services/pythia/src/main.py:LEAD_STAGES`, `count_leads_by_stage` | The internal order is `discovery`, `contacted`, `qualified`, `won`, `not_interested`. Counts start at zero for each known stage, default missing or empty state to `discovery`, and include other state strings if present. |
| `GET /leads` | `services/pythia/src/main.py:list_all_leads` | Calls `list_leads` with a default limit of 100; returns `{"leads": [...], "count": n}` without a route response model. |
| `GET /leads/stage-count` | `services/pythia/src/main.py:get_lead_stage_counts` | Counts the lead scan results (default limit 1,000; `raise_on_error=True`); returns `{"counts": {...}, "total": n}`. `LeadStoreError` yields HTTP 502 with `{"detail": "Lead store unavailable"}`. |
| `GET /leads/{lead_id}` | `services/pythia/src/main.py:get_lead_by_id` | Returns the lead from `get_lead`; the missing branch returns the tuple `({"error": "Lead not found"}, 404)`. |
| `GET /leads/{lead_id}/score` | `services/pythia/src/main.py:get_lead_score` | Returns `LeadScoreResponse` with `lead_id`, `score`, `factors`, and `has_breakdown`; an unknown lead gets an explicit 404 JSON response. |
| `PATCH /leads/{lead_id}` | `services/pythia/src/main.py:update_state` | Passes the supplied state directly to `update_lead_state`. Success returns `success: true`, `lead_id`, and `state`; failure returns `success: false` and `"Lead not found or update failed"`. |

Hestia's lead routes in `services/hestia/src/main.py` proxy list, stage count, detail, score, and PATCH responses as JSON without reshaping them. Its list and count limits default to 100 and 1,000 respectively.

### Store

| File/symbol | Behavior |
| --- | --- |
| `services/pythia/src/store.py:LEAD_PARTITION`, `store_lead` | Uses `CA#Lead`; posts the item and history as a list of dictionaries to Clio `/vimal/item`. |
| `services/pythia/src/store.py:get_lead` | Reads `GET /vimal/item/{app_encoded}?id=…`; returns `ScoredLeadResponse` or `None`. |
| `services/pythia/src/store.py:list_leads` | Posts to `/vimal/scan`, filtered to `app = "CA#Lead"` (store default limit 50). Returns `ScoredLeadResponse` records sorted by `seen_at` descending; fails soft with `[]` unless `raise_on_error=True`. |
| `services/pythia/src/store.py:update_lead_state`, `put_item` | Reads the current lead, appends a UTC ISO timestamped transition, and sends one keyed PUT to `/vimal/item` to set `state` and JSON-serialized `history`. `put_item` treats 200 and 201 as success; mutation returns `False` on a missing lead, request error, or unsuccessful PUT. |

### Collectors

All six collectors inherit `services/pythia/src/collectors/base.py:BaseCollector`, whose `collect` returns `list[RawItem]`. Each constructs the shared `RawItem` with `source=self.source_name`. No collector-specific shape gap was found. The story mentions five collectors; Hacker News is the sixth. Conversion to `ScoredLead` happens later in `services/pythia/src/scorer.py:score_items`.

| File/symbol | `source_name` |
| --- | --- |
| `services/pythia/src/collectors/reddit.py:RedditCollector` | `reddit` |
| `services/pythia/src/collectors/hackernews.py:HackerNewsCollector` | `hackernews` |
| `services/pythia/src/collectors/indeed.py:IndeedCollector` | `indeed` |
| `services/pythia/src/collectors/crunchbase.py:CrunchbaseCollector` | `crunchbase` |
| `services/pythia/src/collectors/google_news.py:GoogleNewsCollector` | `google_news` |
| `services/pythia/src/collectors/producthunt.py:ProductHuntCollector` | `producthunt` |

### Tests

| File/symbol | Coverage |
| --- | --- |
| `services/pythia/tests/test_pythia.py:TestAPI` | PATCH success, not found, and `contacted` with a mocked `src.main.update_lead_state`; score endpoint success and 404. |
| `services/pythia/tests/test_pythia.py:TestCollectors` | Base collector import and dummy registry entry; no per-collector shape or source assertions. |
| `services/pythia/tests/test_stage_counts.py:test_stage_count_empty_zero_fills_known_stages`, `test_stage_count_failed_scan_returns_bad_gateway`, `test_count_leads_by_stage_defaults_missing_state_to_discovery`, `test_stage_count_route_registered_before_lead_id` | Stage-count routing and ordering, zero-filled counts, store failure as 502, and defaulting missing state to `discovery`. |
| `services/pythia/tests/test_stage_mutation_persistence.py:test_stage_mutation_persists_new_stage_and_state_transition_history`, `test_stage_mutation_returns_false_when_put_item_fails`, `test_stage_mutation_not_found_skips_put_item` | Persists state and transition history; covers PUT failure and missing lead. |
| `services/pythia/tests/test_dashboard_stage_aggregation.py:test_dashboard_stage_aggregation_reflects_moved_lead_stage` | COM-1272 seeds a `CA#Lead` record, moves it from `discovery` to `qualified`, and verifies that counts shift while the total stays at one. |

### Where analytics is aggregated

`services/hestia/src/metrics_dashboard.py:build_analytics` queries `CA#Lead` through `query_items`, Pythia latency through `query(PYTHIA_LATENCY_PROMQL)`, and portfolio data through `get_portfolio`. `aggregate_leads_per_month` groups leads by month using `seen_at` or `created_at`; `average_lead_response_hours` measures from `seen_at` to the earliest `contacted` transition. Upstream failures are logged and reported in `degraded` without failing the whole response.

`services/hestia/src/analytics_models.py:AnalyticsResponse` also includes `generated_at` and `degraded`; monthly counts use `MonthlyLeadCount(month, count)`, and portfolio currency defaults to `EUR`. The route handler `services/hestia/src/main.py:analytics` requires admin access. `services/hestia/tests/test_analytics.py` covers successful and degraded aggregation, route authorization, and response shape.

## Confirmed gaps

### G-1 — Missing ordered stage metadata API

**File/symbol:** `services/pythia/src/main.py:LEAD_STAGES` is internal; there is no `GET /leads/stages`. The admin duplicates the sequence in `apps/admin/src/lib/helios.ts:LEAD_STATES`.

**Impact:** Kanban clients cannot discover the canonical stage order or labels from the API. **Recommended follow-up story:** Expose ordered stage metadata via `GET /leads/stages`.

### G-2 — PATCH accepts arbitrary state strings

**File/symbol:** `services/pythia/src/models.py:LeadStateUpdate` accepts a string without checking membership in `LEAD_STAGES`; `services/pythia/src/main.py:update_state` and the `services/hestia/src/main.py:update_lead_state` proxy pass it through.

**Impact:** An unsupported state can be persisted and counted outside the five Kanban columns. **Recommended follow-up story:** Validate PATCH state against `LEAD_STAGES` and test that an invalid state returns HTTP 422.

### G-3 — Lead list envelope mismatch

**File/symbol:** `services/pythia/src/main.py:list_all_leads` returns `{"leads": [...], "count": n}` and `services/hestia/src/main.py:list_leads` proxies it unchanged. `apps/admin/src/lib/api.ts:LeadListResponse` declares `items`, like `ListResponse<T>`, but `apps/admin/src/hooks/useLeads.ts:fetchLeads` reads `data.leads || []`.

**Impact:** The declared client type disagrees with the working runtime contract. **Recommended follow-up story:** Standardize on the `items` envelope or explicitly specify a compatibility contract across Pythia, Hestia, and admin, with contract tests.

### G-4 — Missing `source_url` field

**File/symbol:** `services/pythia/src/models.py:ScoredLead` and `ScoredLeadResponse`, and `apps/admin/src/lib/types.ts:Lead`, use `url`; none defines `source_url`.

**Impact:** The source URL is available, but not under the field name expected by COM-1277. **Recommended follow-up story:** Add a `source_url` field or alias, or document `url` as canonical, and test the agreed contract.

### G-5 — Analytics aggregation lacks message, stage, and source insights

**File/symbol:** `services/hestia/src/analytics_models.py:AnalyticsResponse` and `services/hestia/src/metrics_dashboard.py:build_analytics` expose monthly leads, response times, and portfolio value/currency, but no messages trend, stage WIP breakdown, or per-source lead breakdown. `services/pythia/src/main.py` has lead list, detail, count, score, and state routes, but no analytics endpoint; stage counts are available separately from `get_lead_stage_counts`.

**Impact:** The dashboard cannot get those three insights from the current analytics response. **Recommended follow-up story:** Extend Hestia analytics with message trends and stage/source breakdowns, using a Pythia source analytics endpoint if needed, with aggregation and API tests.

### G-6 — Kanban board UI is absent

**File/symbol:** `apps/admin/src/App.tsx` routes `/leads` and `/leads/:leadId`, but not `/kanban`. `apps/admin/src/pages/LeadsPage.tsx:LeadsPage` renders a Pipeline `DataTable` with a source filter, not drag-and-drop. `apps/admin/src/pages/LeadDetailPage.tsx:LeadDetailPage` has Change State and State History controls, not a board. `apps/admin/src/pages/LeadPipelineLocation.test.tsx` asserts no Kanban page or drag/drop handlers and checks the five `LEAD_STATES`.

**Impact:** Admins can change individual leads' states but cannot move cards or see WIP by column on a board. **Recommended follow-up story:** Build a drag-and-drop Kanban board with WIP counts using `GET /leads`, `GET /leads/stage-count`, and `PATCH /leads/{lead_id}`, with UI tests.

### G-7 — Analytics dashboard UI is absent

**File/symbol:** `apps/admin/src/App.tsx` has no `/analytics` route; `apps/admin/src/pages/LeadPipelineLocation.test.tsx` asserts that analytics/Kanban routes, navigation targets, and page files are absent. The typed client `apps/admin/src/lib/helios.ts:getAnalytics` (alias `fetchAnalytics`) exists, with mapping and failure coverage in `apps/admin/src/lib/analytics.test.ts`.

**Impact:** Admins have no dashboard for metrics the service already supplies. **Recommended follow-up story:** Add a tested admin analytics route and page using `getAnalytics`, with leads/month, response time, and portfolio value charts; add message and stage data when G-5 lands.

### G-8 — Lead list, invalid-stage, and collector contract tests are missing

**File/symbol:** `services/pythia/tests/test_pythia.py:TestAPI` does not assert the `GET /leads` route, envelope, or fields, or cover an invalid-stage PATCH. `TestCollectors` exercises only the base import and dummy registry. Existing stage-count, mutation persistence, and post-move aggregation coverage lives in `test_stage_counts.py`, `test_stage_mutation_persistence.py`, and `test_dashboard_stage_aggregation.py` respectively (see the tests table).

**Impact:** Existing tests verify counts and persistence but do not pin the list and collector contracts or guard invalid-stage rejection. **Recommended follow-up story:** Add list envelope and field assertions, an invalid-stage PATCH test with G-2, and normalization/source tests for all six collectors.

## Recommended follow-up stories

| Gap | Story title |
| --- | --- |
| G-1 | Expose ordered lead stage metadata via API |
| G-2 | Reject unsupported lead states on PATCH |
| G-3 | Standardize the lead list envelope across Pythia, Hestia, and admin |
| G-4 | Resolve the `source_url` versus `url` lead contract |
| G-5 | Aggregate message trends and stage/source breakdowns for analytics |
| G-6 | Build the admin drag-and-drop Kanban board with WIP counts |
| G-7 | Add the admin analytics dashboard route and charts |
| G-8 | Cover the lead list, invalid stage, and six collector contracts |

## Evidence

Previously run on micro-army main (`be7ad4d`):

```sh
cd services/pythia && PYTHONPATH=src:../.. ~/.hermes/cache/scratch/pythia-venv/bin/python -m pytest tests/test_stage_counts.py tests/test_stage_mutation_persistence.py tests/test_dashboard_stage_aggregation.py -q
```

```text
13 passed
```

Previously run on web main (`fbebcdf`):

```sh
cd apps/admin && npx vitest run src/pages/LeadPipelineLocation.test.tsx src/lib/analytics.test.ts
```

```text
Test Files  2 passed (2)
     Tests  13 passed (13)
```

Docs-only checks from the micro-army root:

```sh
git diff --check
git status --short
```

No production tests were needed or rerun for this report.
