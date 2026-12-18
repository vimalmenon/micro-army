# COM-1290 — Existing lead pipeline primitives in Pythia (COM-1075)

## Scope and method

This docs-only review summarizes the lead persistence and state-transition primitives in `services/pythia/src/store.py` and `services/pythia/src/models.py` on `vimalmenon/micro-army` main at `29d5ffd`. The scorer, runner, and routes provide call-site context. No source or test files were modified.

## Summary

**These — LEAD_PARTITION, store_lead, ScoredLead, ScoredLeadResponse, and StateTransition — are the closest existing pipeline primitives in Pythia.**

`ScoredLead` defines the lead shape before storage, `ScoredLeadResponse` defines the public shape for a stored lead, and `StateTransition` defines one history entry. `LEAD_PARTITION` and `store_lead` determine where and how the lead is persisted. Together they form the existing lead persistence and state-transition foundation.

## Core primitives

| Primitive | File and line | Role/details |
| --- | --- | --- |
| `LEAD_PARTITION` | `services/pythia/src/store.py:18` | Module constant `"CA#Lead"` used as the Clio `app` partition key. |
| `store_lead` | `services/pythia/src/store.py:25-43` | `async def store_lead(lead: ScoredLead) -> bool` (line 25) persists a scored lead in DynamoDB via Clio (line 26). It calls `lead.model_dump(mode="json")` (line 29), sets `item["app"] = LEAD_PARTITION` (line 30), and serializes `history` with `[h.model_dump() for h in lead.history]` (line 32). It POSTs to `f"{settings.dynamo_svc_url}/vimal/item"` (lines 33–36). HTTP 200/201 returns `True`; other statuses and `httpx.RequestError` log a warning and return `False` (lines 37–43). |
| `ScoredLead` | `services/pythia/src/models.py:40-71` | A lead after LLM scoring and optional enrichment, ready for storage. Includes `id`, `source`, `url`, `title`, `body`, `company`, `score`, `pain_point`, `fit_reason`, `angle`, `urgency`, and `factors` (lines 42–53); `state` defaults to `"discovery"` and is followed by `seen_at` (lines 54–55). Enrichment fields are `website`, `linkedin`, `contact_name`, `contact_email`, `recent_news`, `tech_stack`, `funding`, `budget_min`, `budget_max`, `budget_confidence`, and `enriched_at` (lines 58–68). History is `list[StateTransition] = []` (line 71). |
| `ScoredLeadResponse` | `services/pythia/src/models.py:74-100` | Public response shape for a stored lead. Exposes identity, source, URL, title, company, scoring fields (including `factors`), `state`, and `seen_at`, but omits `body` (lines 76–88). Includes the same enrichment fields (lines 89–99) and `history: list[StateTransition] = []` (line 100). |
| `StateTransition` | `services/pythia/src/models.py:28-31` | One entry in a lead's state history, with `state: str` (line 30) and `at: str` (line 31). |

## Supporting persistence and transition primitives

| Primitive | File and line | Role/details |
| --- | --- | --- |
| `get_lead` | `services/pythia/src/store.py:46-63` | GETs `/vimal/item/{app_encoded}` with `id` as a query parameter. Parses list-valued `history` into `StateTransition` entries and returns `ScoredLeadResponse`; returns `None` on non-200 responses or request errors. |
| `list_leads` | `services/pythia/src/store.py:66-98` | POSTs to `/vimal/scan` with `#app = :app_val` and `:app_val` set to `LEAD_PARTITION`. Sorts by `seen_at` newest first, parses list-valued `history` into `StateTransition` entries, and returns `list[ScoredLeadResponse]`. On scan failure, returns `[]` by default or raises `LeadStoreError` with `raise_on_error=True`. |
| `put_item` | `services/pythia/src/store.py:101-108` | PUTs the mutation payload to `/vimal/item`; returns `True` for HTTP 200/201 and `False` for other statuses. |
| `update_lead_state` | `services/pythia/src/store.py:111-146` | Reads the current lead, appends a timestamped transition, and sends the state and history together via `put_item`. Returns `False` if the read yields no lead or the write fails. |
| `lead_exists` | `services/pythia/src/store.py:149-161` | Checks for duplicates by deriving `id` as the MD5 hex digest of `f"{source}:{url}"` and GETting `/vimal/item/{app_encoded}` with that `id`. |
| `LeadStateUpdate` | `services/pythia/src/models.py:110-112` | Request body for a state update; contains `state: str` (line 112). |
| `LeadStoreError` | `services/pythia/src/store.py:21-22` | `RuntimeError` subclass used by `list_leads` when scan errors are configured to propagate. |

## Persistence and state-transition flow

1. **Write.** `store_lead` serializes a `ScoredLead` with `history` as a list of dictionaries and POSTs it to Clio under `app = "CA#Lead"` (`services/pythia/src/store.py:25-43`).
2. **Read.** `get_lead` and `list_leads` turn the stored history dictionaries back into `StateTransition` entries and return one or more `ScoredLeadResponse` records (`services/pythia/src/store.py:46-63` and `services/pythia/src/store.py:66-98`).
3. **Move.** `update_lead_state` creates a UTC ISO timestamp and a `StateTransition`-shaped dictionary `{"state": new_state, "at": now}` (`services/pythia/src/store.py:117-118`). It reads the lead with `get_lead`, then dumps the current history entries and appends the new entry (`services/pythia/src/store.py:120-128`). It awaits `put_item` with key `{"app": LEAD_PARTITION, "id": lead_id}` and update expression `SET #st = :s, #hist = :h`. The names map `#st` to `state` and `#hist` to `history`; the values map `:s` to `new_state` and `:h` to `json.dumps(new_history)` (`services/pythia/src/store.py:130-146`).

These primitives accept string states; they do not validate allowed stages or enforce a server-side state machine. Although the `update_lead_state` docstring says "atomically," only the two fields are sent together in one update. The full operation is read-modify-write via Clio, so concurrent updates can overwrite a history entry (`services/pythia/src/store.py:111-146`).

## Why these are the closest existing pipeline foundation

Collectors produce `RawItem` (`services/pythia/src/models.py:19-25`), the scorer converts it to `ScoredLead` (`services/pythia/src/scorer.py:57`), and the runner calls `store_lead` (`services/pythia/src/runner.py:72`). `GET /leads` calls `list_leads` (`services/pythia/src/main.py:95-99`), `GET /leads/stage-count` groups the same read model by state using the `LEAD_STAGES` tuple to initialize counts (`services/pythia/src/main.py:30-39` and `services/pythia/src/main.py:102-111`), and `PATCH /leads/{lead_id}` calls `update_lead_state` (`services/pythia/src/main.py:137-144`).

Pythia has no separate pipeline or board model: the current stage lives on the lead, and stage changes live in its history. Kanban would build on the current state and move operation; analytics would build on the existing lead fields and timestamped history. See the [Pythia stage and analytics data gap report](COM-1281-pythia-stage-data-gap-report.md) for related context.

## Verification

`git diff --check` was clean, including the new report checked with `--no-index`. `git diff --name-only` against `/dev/null` lists only this untracked report; no source or test files changed. No docs tests are required. The [prior focused Pythia stage test run](COM-1281-pythia-stage-data-gap-report.md#evidence) passed 13 tests; those tests were not rerun for this report.
