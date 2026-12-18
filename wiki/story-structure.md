# Story structure

## The rule

- **Main-story grouping:** Every story is either a main story or a sub-story linked to a main-story parent via `parent`. The validator flags stories with neither a parent nor sub-stories as `unparented_story` (counted as `unparented` in the compliance response) and rejects duplicate child identifiers. Group orphan stories under a main-story wrapper.
- **Acceptance criteria:** Every main story must have acceptance criteria, either in structured story specs (`acceptance_criteria`) or in a legacy `## Acceptance criteria` or `## 2. Acceptance Criteria` section in the description. Missing criteria are reported as `missing_acceptance_criteria`.
- **In Review gate:** The lifecycle is `Ready -> In Progress -> In Review -> Done`. Implementers submit work to `In Review` only when acceptance criteria are present and do not self-certify. Only an evidence-backed QA pass moves the story to `Done`; a QA failure returns it to `In Progress` with findings.

## Compliance check

The pure validator `validate_story_structure` in `services/hestia/src/story_structure.py` checks a story and its immediate child links without resolving IDs or writing data.

Hestia's admin-authenticated `GET /po/story-structure/compliance` endpoint (alias: `GET /po/story-structure`) performs no writes. It returns JSON in the shape `{"total": <int>, "missing_acceptance_criteria": <int>, "unparented": <int>}` and returns HTTP 502 on upstream errors. The admin dashboard reads the endpoint fail-soft: a failed compliance fetch does not block the rest of the dashboard.

```sh
curl -H "Authorization: Bearer $TOKEN" \
  https://hestia.completeautomate.com/po/story-structure/compliance
```

## Backfill script

The story-structure backfill (COM-1790) belongs under `services/hestia/scripts/`. The commands below require a checkout that includes `backfill_story_structure.py`; it is not present at `9eb92c6`.

```sh
# Dry run (read-only): prints before counts and planned changes
python3 services/hestia/scripts/backfill_story_structure.py

# Apply: adds missing acceptance-criteria placeholders to main stories and groups orphan stories under a main-story wrapper
python3 services/hestia/scripts/backfill_story_structure.py --apply
```

Dry run is the default and makes no writes. Apply mode is idempotent: running it twice produces the same result. It writes via Clio KV `put_item` with `app` + `id` keys and ISO-formatted `created_at` and `updated_at` timestamps. It fails soft on Clio errors, logging them with `logger.error` without corrupting records.

## Sign-off

Backfill apply mode requires a recorded PO and Oracle sign-off entry in this
section before `--apply` will run. Replace each `_pending_` placeholder with
the approver and approval date after reviewing the dry-run output.

- PO: _pending_ — owner approval required before `--apply`
- Oracle: _pending_ — Oracle approval required before `--apply`

## Backfill audit report

| Metric | Before (dry-run) | After (apply) |
| --- | --- | --- |
| Missing acceptance criteria | _not run_ | _not run_ |
| Unparented stories | _not run_ | _not run_ |

## Related

- [Product decisions](./product-decisions.md)
- [Quality analyst workflow](../docs/quality-analyst-workflow.md)
- [Story-structure validator](../services/hestia/src/story_structure.py)
