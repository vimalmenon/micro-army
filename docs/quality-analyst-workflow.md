# Quality Analyst + In Review gate (COM-1118, COM-1142)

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
target `Done`, and `complete_story` requires a saved pass for the current submission.
`In Review` is active but is not eligible for coding pickup or allocation,
including when picking a main story and its children.

**QA gap checking before sign-off:** Before submitting a QA verdict, the Quality
Analyst should query relevant QA gaps by category (e.g., `api-contract`,
`authentication`, `information-architecture`, `epic-level-qa`) to check whether
the story addresses any open gaps. If the review exposes a new systemic issue
(not a one-off bug), create a QA gap record with the appropriate category,
severity, and description. Use the gap creation fields in the QA review request
(`create_gap`, `gap_category`, `gap_severity`) to create the gap directly from
the review workflow. Gaps are tracked in the issues table with `type:qa-gap`
labels and can be queried via `GET /api/v1/qa/gaps`.

A pass requires evidence, and any supplied evidence must be absolute HTTP(S)
URLs. A fail requires findings. The reviewer is taken from the authenticated
admin's Cognito claims when available and cannot match the story assignee.
QA reviewer identity is separate from implementation finish attribution.

Submitting for review clears any previous verdict and starts a new submission.
With Mnemosyne, read `qa_submission_token` from `GET /po/story/{ID}/specs` along
with the acceptance criteria, and send it as `submission_token` in the Hestia
QA request. Reload and review again if the token no longer matches. After a
failed delivery, retry the same verdict for the same token; `/complete` can
also resume a saved pass for that token, even if Mnemosyne already applied it.

Hestia saves the verdict in Clio before calling Mnemosyne. Mnemosyne is the
source of truth for the applied verdict shown in story specs and atomically
moves a pass to `Done` or a fail to `In Progress`, with no follow-up state
write. Configure a separate `MNEMOSYNE_QA_API_KEY` in both deployments; Hestia
sends it in `X-QA-API-Key` alongside its normal API key. Do not distribute the
QA key to ordinary Mnemosyne clients. A direct
`POST /api/v1/issues/{ID}/state` with `{"state":"Done"}` returns HTTP 422
unless the issue is `In Review` with `qa_verdict=pass`. Existing `Done` stories
are untouched, and repeating a `Done` update on them is a no-op. Entering
`In Review` for a new submission or leaving `Done` clears the stored sign-off.
`mnemo.py state <ID> Done` can no longer bypass QA.

| Action | Admin API | JSON body |
| --- | --- | --- |
| Submit for review | `POST /po/story/COM-X/transition` | `{"state":"In Review"}` |
| Pass | `POST /po/story/COM-X/qa-review` | `{"verdict":"pass","submission_token":"<token>","evidence":["https://ci.example.com/runs/42"]}` |
| Fail | `POST /po/story/COM-X/qa-review` | `{"verdict":"fail","submission_token":"<token>","findings":"The retry path does not meet the timeout criterion."}` |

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

Apply this prompt in the external homelab story-finisher configuration.
Mnemosyne and Hestia reject bypasses even before that operational update.
Deploy Mnemosyne's QA endpoint and Clio's conditional-update support before
deploying this Hestia change.

> When implementation is complete and verified, ensure the story has structured
> acceptance criteria. Submit it from `In Progress` to `In Review` with Hestia
> `POST /po/story/<ID>/transition` and `{"state":"In Review"}`, or run
> `mnemo.py state <ID> In Review`. Never run `mnemo.py state <ID> Done` or call
> `/complete` from `In Progress`. Before submitting a QA verdict, query relevant
> QA gaps by category via `GET /api/v1/qa/gaps` to check whether the story
> addresses any open gaps. If the review exposes a new systemic issue (not a
> one-off bug), create a QA gap record using the gap creation fields in the QA
> review request (`create_gap`, `gap_category`, `gap_severity`). The Quality
> Analyst verifies the acceptance criteria with clickable evidence
> (tests/coverage, CI, or live tag read-back) and submits the verdict and
> submission token to `POST /po/story/<ID>/qa-review`. A pass moves the story to
> `Done`; a fail returns it to `In Progress` with findings.
