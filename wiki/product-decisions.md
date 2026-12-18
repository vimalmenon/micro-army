# Product decisions

## 2026-12-17 — Standing story-structure rule

**Decision (2026-12-17):** Every backlog story follows a standing structure so the Product Owner, grooming, readiness and QA flows agree:

- **Main-story grouping:** every story is either a main story or a sub-story linked to a main-story parent (`parent`). Orphan or unparented stories are grouped under a main-story wrapper.
- **Acceptance criteria:** every main story carries acceptance criteria — structured specs (`acceptance_criteria` in story specs) or a legacy `## Acceptance criteria` / `## 2. Acceptance Criteria` section in the description.
- **In Review lifecycle:** `Ready -> In Progress -> In Review -> Done`. Implementers submit work to `In Review` and do not self-certify; only an evidence-backed QA pass moves a story to `Done`. A fail returns it to `In Progress` with findings.

Enforced by the story-structure validator (`services/hestia/src/story_structure.py`), wired into PO readiness, grooming, suggest/pick and QA flows, checked by `GET /po/story-structure/compliance`, and repaired by the idempotent backfill script. See [`story-structure.md`](./story-structure.md).
