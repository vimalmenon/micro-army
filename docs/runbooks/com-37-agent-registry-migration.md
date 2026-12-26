# COM-37: Migrate existing agents to the configurable agent registry

All 11 active agents are migrated from the hardcoded `ROLE_CATALOG` /
`ROLE_HIERARCHY` in `services/hestia/src/agent_objectives.py` into the Clio-backed
registry app `agents` (`AgentRegistryRecord`, defined in
`services/hestia/src/agent_registry.py`).

`qa` is a Q&A feature, not an agent: it is intentionally excluded from the
registry migration (`MIGRATION_EXCLUDED_AGENT_IDS`) and remains resolvable from
the legacy catalog for backward compatibility.

## Migrated agents (11)

`blog-writer`, `code-analyst`, `content-strategist`, `marketing`, `oracle`,
`product-owner`, `quality-analyst`, `seo`, `sophia`, `ux-designer`,
`youtube-script`.

Each migrated record carries:
- `agent_id`, `name`, `role`, `responsibilities`, `objectives` (seeded from
  responsibilities), `lessons_enabled=true`, `inherits_objectives=true`
- `parent_id` from `ROLE_HIERARCHY`, mirrored as legacy `reports_to`
- `profile_enabled` from the COM-35 profile-aware defaults
  (`seo`/`content-strategist`/`marketing` → `completeautomate` +
  `vimalmenon`; `blog-writer`/`youtube-script` → `vimalmenon`; others → all
  `STORY_PROFILES`)
- legacy `id` mirror equal to `agent_id`

## How migration runs

- **Automatic on hestia startup** (`lifespan` in `services/hestia/src/main.py`):
  calls `migrate_existing_agents()` when `AGENT_REGISTRY_MIGRATE_ON_STARTUP` is
  true (default). It is fail-soft: hestia still boots if Clio is unavailable.
- **Internal endpoint** (API key):
  `POST /api/v1/internal/agent-registry/migrate?dry_run=false&overwrite=false`
- Function: `agent_registry.migrate_existing_agents(dry_run=False, overwrite=False)`

### Behaviour

- Idempotent: agents whose stored document already has the full schema are
  skipped; re-running makes no writes.
- Non-destructive upgrade: existing Clio legacy docs (`id`, `name`, `role`,
  `reports_to`, optional `created_at`) are preserved and enriched with the new
  schema fields. Custom `name`/`role`/`reports_to` and any existing new-schema
  values are kept.
- `overwrite=true` forces the legacy `ROLE_CATALOG` defaults back for the 11
  agents.
- Each record is round-trip validated (`serialize_record` →
  `record_from_document`) before writing; read/malformed/write failures are
  reported in `failed` and do not abort the remaining agents.
- Dry run reports the agents that would be migrated without writing.

Response shape:
`{dry_run, overwrite, total: 11, agent_ids, excluded: ["qa"], migrated, skipped, failed, validated}`

## Backward compatibility

- `ROLE_CATALOG`, `ROLE_HIERARCHY`, `ROLE_RESPONSIBILITIES` and
  `resolve_agent()` remain in `agent_objectives.py` unchanged for existing
  callers (agent performance, self-improvement, objectives derivation, `qa`).
- `default_record()` / `default_registry()` still derive fallback records from
  the legacy catalog; `get_agent_record()` / `list_agent_records()` merge stored
  registry records over defaults, so pre-migration behavior is preserved even if
  a record is missing.
- Saved registry docs keep legacy mirrors `id` and `reports_to` so `/agents`
  consumers continue to read the same records.

## Validation

- `test_agent_registry_migration.py` validates each of the 11 migrated agents
  against `ROLE_CATALOG`/`ROLE_HIERARCHY`, full schema round-trip, legacy
  document upgrade with custom value preservation, idempotency, `overwrite`,
  `dry_run`, fail-soft paths, endpoint auth, and startup flag env override.
