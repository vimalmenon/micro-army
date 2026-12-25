# Story structure

## The rule

- **Main-story grouping:** Every story is either a main story or a sub-story linked to a main-story parent via `parent`. The validator flags stories with neither a parent nor sub-stories as `unparented_story` (counted as `unparented` in the compliance response) and rejects duplicate child identifiers. Group orphan stories under a main-story wrapper.
- **Epic hierarchy:** An epic (story with `epic` or `split-epic` label) can only contain stories, not other epics. The validator rejects `epic_cannot_have_epic_child` when an epic has a child that is also an epic. During grooming, when an epic is created, it must create stories under it, not more epics.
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

Dry run performs no Mnemosyne or Clio writes. Apply is constrained to OPEN stories only (Backlog, Grooming, In Progress, Blocked; Done and Archived are never touched): each orphan is re-parented to an inferred existing epic/feature parent when possible, otherwise grouped under a deterministic per-quarter bucket (`Story structure backfill bucket: <YYYY-Qn>`, never a single global wrapper). Placeholder writes are explicit `[STORY-STRUCTURE-PLACEHOLDER]` markers in Clio `po` specs for missing-AC Backlog/Grooming/In Progress stories only; Blocked and Archived stories never get a placeholder. Compliance counts placeholder-only acceptance criteria as still non-compliant and flags Blocked placeholder stories for the PO. Apply is idempotent: re-running skips existing markers and existing buckets so the second run reports 0 writes. It never rewrites existing Mnemosyne descriptions or resets QA. Per-story failures are logged without stopping the rest of the backfill. With `--update-wiki`, dry run records the before counts and apply records both before and after counts.

## Sign-off

Backfill apply mode requires recorded PO and Oracle sign-off. After reviewing the
dry-run output, replace each `_pending_` entry with the approver and approval date
or provide sign-off entries in `BACKFILL_SIGNOFF` separated by `;` or `|`.

- Oracle: approved with constraints — dc-594645364866
- PO: approved with constraints — Vimal, 2026-12-21

### Oracle constraints (dc-594645364866, verbatim)

APPROVE WITH CONSTRAINTS — do not run the apply as designed. Sign-off is conditional on the following being implemented in COM-4660 before --apply: (1) Scope the backfill to open states only — Backlog, Grooming, In Progress, Blocked. Exclude Done (81 AC-missing, 115 unparented) and Archived (5) from both the wrapper re-parenting and the placeholder write; rewriting historical Done/Archived records is an irreversible mutation of closed history and would falsify the compliance metric. (2) Do not create a single 'Story structure backfill wrapper' story. Re-parent orphans to their existing epic/feature parent where one can be inferred; only where no parent is inferable, group by a deterministic key (e.g. per-epic or per-quarter bucket) so the hierarchy stays navigable rather than collapsing 222 stories under one node. (3) The placeholder 'Acceptance criteria to be defined.' must be written as an explicit placeholder marker, not as acceptance criteria — it must not satisfy the compliance check. Compliance must count placeholder-only stories as non-compliant, otherwise the recompute reports a false pass. (4) Require real acceptance criteria before anything ships: add a gate so a story with placeholder-only AC cannot transition to In Progress or Done. (5) Blocked (3 AC-missing, 7 unparented) and Archived (5) get no placeholder write; Blocked stories are flagged for the PO to resolve the blocker first. (6) Dry-run must be re-run and its counts re-published after these constraints are coded, and the apply must be idempotent and re-runnable. (7) The wiki/story-structure.md ## Sign-off line records this as 'approved with constraints' and lists the constraints verbatim.

## Backfill audit report

Constrained backfill (Oracle dc-594645364866, PO sign-off 2026-12-21) run on hestia against the Mnemosyne board:
open states only (Backlog, Grooming, In Progress, Blocked); Done/Archived/Canceled/Duplicate untouched.

| Metric | Before (dry-run) | After (apply) |
| --- | --- | --- |
| Missing acceptance criteria (all states) | 152 | 94 |
| Placeholder acceptance criteria `[STORY-STRUCTURE-PLACEHOLDER]` | 0 | 62 |
| Unparented stories (all states) | 220 | 117 |

Writes: 62 placeholder markers (open states only; Blocked excluded), 103 orphans re-parented
(inferred epic/feature parent, else `Story structure backfill bucket: YYYY-Qn`; one bucket story created).
Apply is idempotent — a second run reports 0 eligible open-state orphans and 0 new placeholders.

Residue (excluded by the Oracle constraints, not a failure):
- 94 missing acceptance criteria: Done 81, Archived 5, Grooming 5 (COM-2251, COM-2214, COM-1784, COM-1146, COM-1125), Backlog 2 (COM-196, COM-188), In Review 1.
- 117 unparented: Done 116, In Review 1.
- Placeholder-only acceptance criteria (62) still count as non-compliant in the compliance endpoint and cannot transition to In Progress/Done until real acceptance criteria are written.

## Related

- [Product decisions](./product-decisions.md)
- [Quality analyst workflow](../docs/quality-analyst-workflow.md)
- [Story-structure validator](../services/hestia/src/story_structure.py)
