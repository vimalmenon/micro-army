# COM-1081 - Linear/backlog tooling review (Business Operations non-gating)

## Scope and method

Reviewed three modules under `services/hestia/src/`:

| Module | Responsibility |
| --- | --- |
| `linear_client.py` | COM team Linear GraphQL client; legacy fallback when Mnemosyne is not selected. |
| `po.py` | Product Owner ranking, suggestions, and backlog operations through `issue_client.py`. |
| `product_management_map.py` | Renders and publishes the read-only Product Management wiki map. |

Scanned the three modules for `COM-135`, `COM-138`, `Business Operations`,
`/leads`, and `/portfolio`, checked their imports, and traced the `ISSUE_STORE`
selector in `issue_client.py`.

## Findings and decision

- None of the three modules references COM-135 or COM-138, or the `/leads`
  and `/portfolio` routes. `linear_client.py` imports only standard-library
  modules, `httpx`, `config`, and `athena_client`. Since the COM-991 hot-path
  cutover, `po.py` imports issue-store operations from `issue_client`, not
  directly from `linear_client`. Those operations read and write only the
  selected issue store; there is no import or gating dependency that lets
  backlog tooling block Business Operations delivery.
- The wiki map incorrectly named Linear as the unqualified source of truth.
  It now documents the selector, Mnemosyne in homelab production
  (`ISSUE_STORE=mnemosyne`), the legacy Linear fallback, and Business
  Operations independence. The map's explicit Business Operations wording
  is documentation, not a dependency.
- The issue-store and SPA status supplied for this review is consistent with
  the source scan: Mnemosyne records COM-135 (lead pipeline Kanban) and COM-138
  (analytics dashboard) are Archived, as is their parent COM-124 (Epic 3).
  The admin SPA has `/leads` (pipeline table and filters), `/leads/:leadId`
  (detail), `/portfolio`, and `/messages`, but no Kanban drag-and-drop board
  or analytics dashboard route/page yet. Those gaps are not gated by
  backlog tooling; Business Operations verification is tracked separately
  in COM-1075, COM-1076, COM-1077, COM-1078, COM-1079, COM-1080, and COM-1082.

**Decision:** Documentation correction only. No functional change to
`linear_client.py` or `po.py` is needed, and backlog tooling is not a
blocker to Business Operations delivery.

## Evidence

- `test_product_management_map.py`: extended
  `test_render_contains_routes_and_headers` and `test_render_notes_no_linear_writeback`.
- `test_backlog_tooling_isolation.py`:
  `test_reviewed_tooling_has_no_business_operations_references`,
  `test_po_does_not_import_linear_client_directly`,
  `test_linear_client_is_isolated_to_http_and_config`,
  `test_issue_store_selector_prefers_mnemosyne_production`,
  `test_rendered_map_documents_business_operations_independence`, and
  `test_linear_client_get_backlog_remains_fail_soft_without_key`.

From `services/hestia`, using the Hestia test environment:

```sh
PYTHONPATH=src:../.. python -m pytest tests/test_product_management_map.py tests/test_backlog_tooling_isolation.py -q --cov=product_management_map --cov-report=term-missing
CLIO_SVC_URL=http://127.0.0.1:9 DYNAMO_SVC_URL=http://127.0.0.1:9 PYTHONPATH=src:../.. python -m pytest tests/ -q
```

From the repository root:

```sh
black --check services/hestia/src/product_management_map.py services/hestia/tests/test_product_management_map.py services/hestia/tests/test_backlog_tooling_isolation.py
isort --profile black --check-only services/hestia/src/product_management_map.py services/hestia/tests/test_product_management_map.py services/hestia/tests/test_backlog_tooling_isolation.py
git diff --check
```
