# COM-32: Configurable agent registry

The agent registry replaces the hardcoded `ROLE_CATALOG` in
`services/hestia/src/agent_objectives.py` as the configurable source of truth
for agents, while remaining backward-compatible with existing agents during
migration.

## Schema — `AgentRegistryRecord` (`services/hestia/src/agent_registry.py`)

| Field | Type | Notes |
|-------|------|-------|
| `agent_id` | string | unique id; aliases (`po`, `apollo`, ...) are canonicalized |
| `name` | string | display name |
| `role` | string | role summary |
| `responsibilities` | list[string] | responsibilities |
| `parent_id` | string \| null | hierarchy parent (`None` for root Oracle) |
| `profile_enabled` | list[string] | profiles where the agent is active (default all `STORY_PROFILES`) |
| `objectives` | list[dict] | objective entries (`text`, optional `metric`, `source`, ...) |
| `lessons_enabled` | bool | whether lessons are injected for the agent |

## Storage

Records are stored in Clio KV app `agents` keyed by `agent_id` (Clio is backed
by PostgreSQL after COM-25..COM-29). Saved documents include legacy mirrors
`id` and `reports_to` so existing `/agents` consumers keep working.

### Backward compatibility / migration

- `default_record()` / `default_registry()` derive default records from the
  legacy `ROLE_CATALOG` + `ROLE_HIERARCHY`.
- `get_agent_record()` reads Clio, normalizes legacy records (`id`,
  `reports_to`), and falls back to the default when missing.
- `list_agent_records()` merges stored records over the defaults, so all
  existing agents remain visible before seeding.
- `seed_default_registry(dry_run=False, overwrite=False)` writes the 11 default
  records into Clio; existing records are skipped unless `overwrite=True`.

## API

- `GET /api/v1/agent-registry/records` — list merged registry records (admin)
- `GET /api/v1/agent-registry/records/{agent_id}` — get one record (admin)
- `PUT /api/v1/agent-registry/records/{agent_id}` — save/upsert one record
  (admin strict; validates hierarchy references and rejects cycles)
- `POST /api/v1/internal/agent-registry/seed?dry_run=false&overwrite=false` —
  seed default records (internal API key)

`GET /api/v1/agent-registry` (existing endpoint) now also exposes the new
schema fields (`agent_id`, `responsibilities`, `parent_id`, `profile_enabled`,
`lessons_enabled`) while keeping `id`, `reports_to`, timestamps and objectives.
