# Quality Analyst + In Review gate (COM-1118)

**Decision date: 2026-12-17.** PM/PO and Oracle agreed to add the Quality Analyst
AI team member for independent QA sign-off, require structured acceptance
criteria on every main story, and put `In Review` between `In Progress` and
`Done`. The implementer does not self-certify. QA accepts only clickable
verification links (tests/coverage, CI runs, or live tag read-back) and records
the verdict, reviewer, and review time.

## Lifecycle and API

`Ready` -> `In Progress` -> `In Review` -> `Done`. Moving from `In Progress`
to `In Review` requires acceptance criteria. The backend also recognizes an
existing non-empty `## Acceptance criteria` or `## 2. Acceptance Criteria`
section for older stories. New stories cannot use `In Review` as an intake state. A QA
pass with evidence moves the story to `Done`; a fail returns it to
`In Progress` with findings for the implementer. Generic transitions cannot
target `Done`, and `complete_story` requires `In Review` and `qa_verdict=pass`.
`In Review` is active but is not eligible for coding pickup or allocation,
including when picking a main story and its children.

A pass requires evidence, and any supplied evidence must be absolute HTTP(S)
URLs. A fail requires findings. The reviewer is taken from the authenticated
admin's Cognito claims when available and cannot match the story assignee.
QA reviewer identity is separate from implementation finish attribution.

Submitting for review clears any previous verdict and starts a new submission.
Saving specs also clears the verdict and invalidates any in-flight review of
that submission. Reload the story if a concurrent review loses the conditional
write. `/complete` can retry a move to `Done` if the pass was saved but the state
transition failed, provided the story is still `In Review` with a persisted pass.

| Action | Admin API | JSON body |
| --- | --- | --- |
| Submit for review | `POST /po/story/COM-X/transition` | `{"state":"In Review"}` |
| Pass | `POST /po/story/COM-X/qa-review` | `{"verdict":"pass","findings":"","evidence":["https://ci.example.com/runs/42"]}` |
| Fail | `POST /po/story/COM-X/qa-review` | `{"verdict":"fail","findings":"The retry path does not meet the timeout criterion."}` |

Frontend wiring lives in `vimalmenon/web`: Backlog filter, board, QA sign-off
panel, and the Quality Analyst entry in the AI Team directory.

## Product-decisions wiki entry (to publish)

Append to the `product-decisions` wiki article:

```markdown
## 2026-12-17 - Quality Analyst + In Review gate (COM-1118)

PM/PO and Oracle approved an independent Quality Analyst AI team member and
structured acceptance criteria on every main story. Implementers submit work
from In Progress to In Review and do not self-certify. QA verifies the
criteria using clickable evidence links (tests/coverage, CI runs, or live tag
read-back). A pass moves the story to Done; a fail returns it to In Progress
with findings. Persist the verdict, reviewer, and review time.
```

## Oracle knowledge entry (to publish)

Append via `oracle._append_knowledge`:

```markdown
- 2026-12-17 (COM-1118): Require structured acceptance criteria on main
  stories and independent Quality Analyst sign-off in In Review. Only an
  evidence-backed QA pass moves to Done. A fail returns to In Progress with
  findings. Record verdict, reviewer, and review time.
```

## Story-finisher tick prompt rule

**Rollout prerequisite (PR #307, review thread #4955906435):** Update the homelab
story-finisher tick prompt **before deploying this gate**. It must submit
implemented stories to `In Review` instead of calling `/complete` from
`In Progress`. `/complete` rejects stories unless they are `In Review` with a
persisted QA pass. The homelab prompt is maintained outside these repositories.
Deploy the Clio conditional-update support before Hestia so QA verdict writes
cannot run against a Clio version that ignores the submission condition.

> When implementation is complete and verified: ensure structured acceptance criteria exist; move story In Progress -> In Review (never directly to Done); QA agent (Quality Analyst) verifies acceptance criteria with clickable evidence (tests/coverage, CI, live tag read-back), records pass -> Done or fail -> In Progress with findings.
