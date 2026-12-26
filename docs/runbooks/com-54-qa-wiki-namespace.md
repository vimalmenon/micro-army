# COM-54 — QA wiki namespace and business-logic store

The quality-analyst owns a QA documentation namespace parallel to
`coding-standards` (code-analyst) and `design-standards` (ux-designer). The
namespace is made of three wiki articles in the shared Clio `app="wiki"`
partition plus two dedicated Clio KV stores for structured QA data.

> Clio is the DynamoDB-compatible KV store used by the platform (now backed by
> PostgreSQL after COM-29/COM-50). Wiki articles remain under `app="wiki"` and
> are read/written through `services/hestia/src/clio_client.py` (and Athena).

## Wiki articles (owner: `quality-analyst`)

| Article id | Title | Purpose |
|---|---|---|
| `qa-standards` | QA Standards — Epic-Level Validation | QA mandate, evidence requirements, epic-level validation criteria, profile-adaptive scope, documentation/register process |
| `qa-business-logic` | QA Business Logic Register | Living index of per-feature business-logic documentation (flows, rules, endpoints/routes, edge cases, acceptance criteria) |
| `qa-gap-register` | QA Gap Register | Register-only gaps with categories, severity, status and human triage notes |

Articles are seeded idempotently on Hestia startup (`seed_qa_wiki_articles()` in
`services/hestia/src/main.py` lifespan, fail-soft) and can be seeded manually:

```bash
cd services/hestia
PYTHONPATH=src:../.. python3 scripts/seed_qa_wiki.py          # create missing only
PYTHONPATH=src:../.. python3 scripts/seed_qa_wiki.py --overwrite
PYTHONPATH=src:../.. python3 scripts/seed_qa_wiki.py --sync-stores
```

Startup never overwrites an existing article, so scanner/triage updates are
preserved. `--overwrite` is the explicit reset path.

## Structured stores

Defined in `services/hestia/src/qa_wiki.py`:

### `qa-business-logic`

One document per feature/profile, id `<profile>:<feature-slug>` (`all` for shared
platform logic). Fields: `feature`, `feature_slug`, `feature_id`, `profile`,
`source`, `documentation` (object with e.g. `summary`, `flows`, `rules`,
`endpoints`, `routes`, `edge_cases`, `acceptance_criteria`), timestamps.

- `save_business_logic_doc(feature, documentation, *, profile="all", source="qa_scanner")`
- `get_business_logic_doc(feature, *, profile="all")`
- `list_business_logic_docs(*, profile=None, feature=None)`
- `business_logic_doc_id(feature, profile)`
- `render_business_logic_markdown(docs)` / `sync_qa_business_logic_article()`

### `qa-gap-register`

Deduplicated gaps keyed by a stable sha1 fingerprint of
`profile + feature + category + title + location`. Repeat scans increment
`seen_count` and refresh `last_seen_at`; closed (`resolved`/`dismissed`) gaps
suppress re-creation unless `reopen=True`. No story filing is performed here.

- Categories: `missing-acceptance-criteria`, `undocumented-business-flow`,
  `untested-edge-case`, `logic-mismatch`.
- Severity: `low`, `medium`, `high`, `critical`.
- Status: `open` → `triaged` → `accepted` → `resolved` | `dismissed`.
- `upsert_gap(gap=None, **fields)`
- `get_gap(gap_id)` / `list_gaps(*, status=None, profile=None, category=None, feature=None, severity=None)`
- `update_gap_status(gap_id, status, *, triage_note=None, triaged_by=None)`
- `render_gap_register_markdown(gaps)` / `sync_qa_gap_register_article()`

## Verification

1. Startup seeded the three articles (or run the seed script manually).
2. Athena read-back via ingress (`Host: wiki.homelab.local`):

```bash
curl -s -H "Host: wiki.homelab.local" http://192.168.10.200/wiki/qa-standards
curl -s -H "Host: wiki.homelab.local" http://192.168.10.200/wiki/qa-business-logic
curl -s -H "Host: wiki.homelab.local" http://192.168.10.200/wiki/qa-gap-register
```

Expected: HTTP 200 with `author: quality-analyst` and QA tags.

## Tests

```bash
cd services/hestia
CLIO_SVC_URL=http://127.0.0.1:9 DYNAMO_SVC_URL=http://127.0.0.1:9 \
  PYTHONPATH=src:../.. python3 -m pytest tests/test_qa_wiki.py tests/test_clio_client.py tests/test_qa.py -q
```

`tests/test_qa_wiki.py` covers article specs/seeding (create/skip/overwrite/fail-soft),
business-logic doc CRUD/filters, gap fingerprints/dedupe/suppression/reopen,
triage transitions and markdown rendering/sync.
