# Story structure

## The rule

- **Main-story grouping:** Every story is either a main story or a sub-story linked to a main-story parent via `parent`. The validator flags stories with neither a parent nor sub-stories as `unparented_story` (counted as `unparented` in the compliance response) and rejects duplicate child identifiers. Group orphan stories under a main-story wrapper.
- **Acceptance criteria:** Every main story must have acceptance criteria, either in structured story specs (`acceptance_criteria`) or in a legacy `## Acceptance criteria` or `## 2. Acceptance Criteria` section in the description. Missing criteria are reported as `missing_acceptance_criteria`.
- **In Review gate:** The lifecycle is `Ready -> In Progress -> In Review -> Done`. Implementers submit work to `In Review` only when acceptance criteria are present and do not self-certify. Only an evidence-backed QA pass moves the story to `Done`; a QA failure returns it to `In Progress` with findings.

## Compliance check

The pure validator `validate_story_structure` in `services/hestia/src/story_structure.py` checks a story and its immediate child links without resolving IDs or writing data.

Hestia's admin-authenticated `GET /po/story-structure/compliance` endpoint (alias: `GET /po/story-structure`) performs no writes. Counts come from the Mnemosyne backlog and Clio KV records keyed by `app="po"` and `id="specs:<identifier>"`, not the empty, unused `app="story"` partition. The endpoint returns `{"total": <int>, "missing_acceptance_criteria": <int>, "unparented": <int>}` and returns HTTP 502 on upstream errors. The admin dashboard reads the endpoint fail-soft: a failed compliance fetch does not block the rest of the dashboard.

```sh
curl -H "Authorization: Bearer $TOKEN" \
  https://hestia.completeautomate.com/po/story-structure/compliance
```

## Backfill script

The Mnemosyne story-structure backfill (COM-4660) lives at `services/hestia/scripts/backfill_story_structure.py`.

```sh
# Dry run (default): prints before counts
python3 services/hestia/scripts/backfill_story_structure.py

# Apply and record before/after counts in the wiki
python3 services/hestia/scripts/backfill_story_structure.py --apply --update-wiki
```

Dry run performs no Mnemosyne or Clio writes. Apply creates or reuses a main-story wrapper, links orphans via a Mnemosyne `parent_id` PATCH, and writes placeholders for the remaining missing acceptance criteria only to Clio `po` specs. It never rewrites existing Mnemosyne descriptions or resets QA. Per-story failures are logged without stopping the rest of the backfill. With `--update-wiki`, dry run records the before counts and apply records both before and after counts.

## Sign-off

Backfill apply mode requires recorded PO and Oracle sign-off. After reviewing the
dry-run output, replace each `_pending_` entry with the approver and approval date
or provide sign-off entries in `BACKFILL_SIGNOFF` separated by `;` or `|`.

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
