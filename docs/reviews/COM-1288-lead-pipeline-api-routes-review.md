# COM-1288 — Lead pipeline API route review (Pythia and Hestia)

## Scope and method

This docs-only review inspected the FastAPI route decorators and lead handlers in `services/pythia/src/main.py` and `services/hestia/src/main.py` on micro-army `origin/main` at `1856fe9`. No source files were modified. The inventory counts 8 Pythia route decorators and 147 Hestia route decorators. These counts exclude non-decorator `app.add_route(...)` and `app.include_router(...)` registrations and Hestia's non-route `@app.exception_handler(...)` decorator, noted below.

## Verdict

**Lead pipeline API routes are PRESENT in both Pythia and Hestia; absence is NOT confirmed.**

| File | Line | Method | Path | Handler | Purpose |
| --- | ---: | --- | --- | --- | --- |
| `services/pythia/src/main.py` | 95 | GET | `/leads` | `list_all_leads` | List leads, newest first |
| `services/pythia/src/main.py` | 102 | GET | `/leads/stage-count` | `get_lead_stage_counts` | Count leads by stage |
| `services/pythia/src/main.py` | 114 | GET | `/leads/{lead_id}` | `get_lead_by_id` | Get lead detail |
| `services/pythia/src/main.py` | 123 | GET | `/leads/{lead_id}/score` | `get_lead_score` | Get lead score and factor breakdown |
| `services/pythia/src/main.py` | 137 | PATCH | `/leads/{lead_id}` | `update_state` | Transition the lead stage and record it in history |
| `services/hestia/src/main.py` | 3395 | GET | `/leads` | `list_leads` | Proxy lead listing to Pythia |
| `services/hestia/src/main.py` | 3404 | GET | `/leads/stage-count` | `lead_stage_counts` | Proxy lead counts by stage to Pythia |
| `services/hestia/src/main.py` | 3419 | GET | `/leads/{lead_id}` | `get_lead` | Proxy lead detail to Pythia |
| `services/hestia/src/main.py` | 3428 | GET | `/leads/{lead_id}/score` | `get_lead_score` | Proxy lead score and factor breakdown to Pythia |
| `services/hestia/src/main.py` | 3439 | PATCH | `/leads/{lead_id}` | `update_lead_state` | Proxy the lead stage transition to Pythia |

A lead listing endpoint exists in both files (Pythia `GET /leads`; Hestia proxy `GET /leads`) and a stage-transition endpoint exists in both files (Pythia `PATCH /leads/{lead_id}`; Hestia proxy `PATCH /leads/{lead_id}`).

## All route decorators

A total of 155 route-decorator entries are listed across the two files.

### `services/pythia/src/main.py` (8 route decorators)

| Line | Method | Path | Handler |
| ---: | --- | --- | --- |
| 72 | GET | `/health` | `health` |
| 77 | POST | `/run` | `run` |
| 84 | POST | `/generate` | `generate_text` |
| 95 | GET | `/leads` | `list_all_leads` |
| 102 | GET | `/leads/stage-count` | `get_lead_stage_counts` |
| 114 | GET | `/leads/{lead_id}` | `get_lead_by_id` |
| 123 | GET | `/leads/{lead_id}/score` | `get_lead_score` |
| 137 | PATCH | `/leads/{lead_id}` | `update_state` |

### `services/hestia/src/main.py` (147 route decorators)

| Line | Method | Path | Handler |
| ---: | --- | --- | --- |
| 440 | POST | `/internal/kokoro/speech` | `kokoro_speech_handler` |
| 441 | POST | `/kokoro/speech` | `kokoro_speech_handler` |
| 531 | GET | `/health` | `health` |
| 539 | GET | `/api/v1/services/status` | `services_status` |
| 548 | GET | `/api/v1/health-probes` | `health_probes` |
| 556 | GET | `/api/v1/self-health` | `self_health` |
| 562 | POST | `/api/v1/self-health/check` | `self_health_check` |
| 570 | GET | `/api/v1/services/{name}/history` | `service_history` |
| 580 | GET | `/api/v1/services/{name}/metrics` | `service_metrics` |
| 594 | GET | `/api/v1/analytics` | `analytics` |
| 605 | GET | `/api/v1/release-notes` | `release_notes` |
| 613 | POST | `/api/v1/logs/query` | `logs_query` |
| 624 | POST | `/api/v1/search` | `unified_search` |
| 630 | GET | `/api/v1/logs/services` | `logs_services` |
| 638 | GET | `/api/v1/activity` | `activity_query` |
| 656 | GET | `/api/v1/alerts` | `alerts` |
| 662 | POST | `/api/v1/alerts/{alert_id}/ack` | `acknowledge_alert` |
| 672 | POST | `/api/v1/alerts/{alert_id}/mute` | `mute_alert` |
| 682 | POST | `/api/v1/alerts/{alert_id}/snooze` | `snooze_alert` |
| 692 | GET | `/api/v1/alerts/routing` | `get_alert_routing` |
| 702 | PUT | `/api/v1/alerts/routing/{tier}` | `update_alert_routing` |
| 716 | POST | `/api/v1/digest/generate` | `generate_daily_digest` |
| 724 | GET | `/api/v1/digest/latest` | `latest_daily_digest` |
| 740 | GET | `/api/v1/digest/config` | `digest_config` |
| 748 | PUT | `/api/v1/digest/config` | `update_digest_config` |
| 759 | GET | `/api/v1/cluster/nodes` | `cluster_nodes` |
| 768 | GET | `/api/v1/backups/status` | `backups_status` |
| 776 | POST | `/api/v1/actions/run` | `run_action` |
| 784 | GET | `/api/v1/actions/log` | `action_log` |
| 790 | POST | `/api/v1/screenshots` | `add_screenshot_endpoint` |
| 806 | GET | `/api/v1/screenshots` | `list_screenshots_endpoint` |
| 823 | GET | `/api/v1/screenshots/{screenshot_id}` | `get_screenshot_endpoint` |
| 837 | DELETE | `/api/v1/screenshots/{screenshot_id}` | `delete_screenshot_endpoint` |
| 851 | GET | `/api/v1/screenshots/{screenshot_id}/image` | `screenshot_image_endpoint` |
| 865 | POST | `/api/v1/screenshots/{screenshot_id}/suggest` | `suggest_screenshot_endpoint` |
| 880 | GET | `/api/v1/schedules` | `list_schedules_endpoint` |
| 893 | GET | `/api/v1/schedules/cluster` | `list_cluster_schedules_endpoint` |
| 924 | POST | `/api/v1/schedules/preview` | `preview_schedule_endpoint` |
| 942 | GET | `/api/v1/schedules/{name}` | `get_schedule_endpoint` |
| 955 | PUT | `/api/v1/schedules/{name}` | `update_schedule_endpoint` |
| 970 | PATCH | `/api/v1/schedules/{name}` | `set_schedule_enabled_endpoint` |
| 983 | POST | `/api/v1/schedules/{name}/run` | `run_schedule_endpoint` |
| 996 | POST | `/api/v1/events` | `ingest_events_endpoint` |
| 1016 | POST | `/api/v1/telemetry` | `telemetry_record` |
| 1028 | GET | `/api/v1/telemetry` | `telemetry_counts` |
| 1042 | POST | `/api/v1/story-features/classify` | `classify_story_features` |
| 1058 | POST | `/api/v1/internal/story-features/classify` | `internal_classify_story_features` |
| 1082 | POST | `/api/v1/internal/oracle-po-sync` | `internal_oracle_po_sync` |
| 1095 | POST | `/api/v1/internal/scope-drift` | `internal_scope_drift` |
| 1108 | POST | `/api/v1/internal/backlog-cleanup` | `internal_backlog_cleanup` |
| 1126 | POST | `/api/v1/internal/oracle-parameter-review` | `internal_oracle_parameter_review` |
| 1139 | POST | `/api/v1/internal/scope-allocation-proposal` | `internal_scope_allocation_proposal` |
| 1152 | POST | `/api/v1/internal/ux-story-generator` | `internal_ux_story_generator` |
| 1166 | POST | `/api/v1/internal/designer-review` | `internal_designer_review` |
| 1186 | POST | `/api/v1/internal/suggest-next-refresh` | `internal_suggest_next_refresh` |
| 1199 | POST | `/api/v1/internal/in-progress-refresh` | `internal_in_progress_refresh` |
| 1209 | POST | `/api/v1/internal/story-attribution` | `internal_story_attribution` |
| 1227 | POST | `/internal/grooming/pass` | `internal_grooming_pass` |
| 1243 | POST | `/internal/grooming/split` | `internal_grooming_split` |
| 1356 | POST | `/internal/stories/{id}/questions/{qid}/answer` | `internal_answer_blocked_question` |
| 1387 | POST | `/internal/stories/{id}/questions` | `internal_post_story_questions` |
| 1697 | POST | `/internal/retro/daily` | `internal_retro_daily` |
| 1715 | POST | `/api/v1/internal/import-linear` | `internal_import_linear` |
| 1728 | GET | `/api/v1/story-features` | `list_story_features_endpoint` |
| 1743 | GET | `/api/v1/story-features/rollup` | `story_features_rollup` |
| 1758 | GET | `/api/v1/story-features/{feature}/stories` | `story_feature_stories` |
| 1775 | GET | `/api/v1/features` | `list_features` |
| 1789 | GET | `/api/v1/features/{key}` | `get_feature` |
| 1807 | GET | `/api/v1/oracle/guidelines` | `oracle_list_guidelines` |
| 1822 | POST | `/api/v1/oracle/guidelines` | `oracle_upsert_guideline` |
| 1836 | GET | `/api/v1/oracle/guidelines/{guideline_id}` | `oracle_get_guideline` |
| 1853 | DELETE | `/api/v1/oracle/guidelines/{guideline_id}` | `oracle_delete_guideline` |
| 1868 | POST | `/api/v1/oracle/query` | `oracle_query` |
| 1884 | GET | `/api/v1/oracle/focus` | `oracle_focus_endpoint` |
| 1899 | POST | `/api/v1/oracle/focus` | `oracle_set_focus` |
| 1914 | GET | `/api/v1/oracle/focus-areas` | `oracle_list_focus_areas` |
| 1927 | POST | `/api/v1/oracle/focus-areas` | `oracle_add_focus_area` |
| 1942 | POST | `/api/v1/oracle/focus-areas/activate` | `oracle_activate_focus_area` |
| 1957 | DELETE | `/api/v1/oracle/focus-areas` | `oracle_delete_focus_area` |
| 1972 | POST | `/api/v1/oracle/focus-areas/clear` | `oracle_clear_active_focus` |
| 1985 | GET | `/api/v1/oracle/gap-report` | `oracle_gap_report` |
| 2003 | POST | `/api/v1/oracle/improve` | `oracle_improve` |
| 2018 | GET | `/api/v1/oracle/proposals` | `oracle_list_proposals` |
| 2033 | POST | `/api/v1/oracle/proposals/{proposal_id}/approve` | `oracle_approve_proposal` |
| 2050 | POST | `/api/v1/oracle/proposals/{proposal_id}/reject` | `oracle_reject_proposal` |
| 2067 | GET | `/api/v1/oracle/decisions` | `oracle_list_decisions` |
| 2082 | POST | `/api/v1/oracle/decisions/{decision_id}/feedback` | `oracle_flag_decision` |
| 2099 | GET | `/api/v1/oracle/questions` | `oracle_list_questions` |
| 2114 | POST | `/api/v1/oracle/questions` | `oracle_ask_question` |
| 2127 | POST | `/api/v1/oracle/questions/{question_id}/answer` | `oracle_answer_question` |
| 2143 | POST | `/api/v1/oracle/digest` | `oracle_digest` |
| 2173 | GET | `/api/v1/hub/knowledge` | `hub_browse_knowledge` |
| 2200 | POST | `/api/v1/hub/knowledge/publish` | `hub_publish_knowledge` |
| 2230 | GET | `/api/v1/oracle/knowledge` | `oracle_get_knowledge` |
| 2243 | GET | `/api/v1/oracle/scope` | `oracle_get_scope` |
| 2257 | PUT | `/api/v1/oracle/scope` | `oracle_update_scope` |
| 2290 | PATCH | `/api/v1/oracle/scope` | `oracle_patch_scope` |
| 2326 | GET | `/api/v1/oracle/scope/versions` | `get_oracle_scope_versions` |
| 2343 | GET | `/api/v1/oracle/scope/audit` | `get_oracle_scope_audit` |
| 2362 | GET | `/api/v1/oracle/scope/versions/{version}` | `get_oracle_scope_version` |
| 2382 | GET | `/api/v1/oracle/scope/diff` | `diff_oracle_scope_versions` |
| 2416 | POST | `/api/v1/oracle/scope/rollback` | `rollback_oracle_scope` |
| 2435 | GET | `/api/v1/oracle/scope/drift` | `oracle_scope_drift` |
| 2457 | GET | `/api/v1/oracle/scope/profiles/drift` | `oracle_scope_profile_drift` |
| 2476 | POST | `/api/v1/oracle/scope/simulate` | `simulate_oracle_scope` |
| 2499 | GET | `/api/v1/oracle/scope/simulate/{sim_id}` | `get_oracle_scope_simulation` |
| 2518 | POST | `/api/v1/oracle/scope/simulate/{sim_id}/apply` | `apply_oracle_scope_simulation` |
| 2547 | POST | `/api/v1/oracle/scope/simulate/{sim_id}/approve` | `approve_oracle_scope_simulation` |
| 2578 | POST | `/api/v1/oracle/scope/simulate/{sim_id}/reject` | `reject_oracle_scope_simulation` |
| 2602 | POST | `/api/v1/oracle/scope/change-requests` | `create_oracle_scope_change_request` |
| 2628 | POST | `/api/v1/oracle/scope/change-requests/{request_id}/transition` | `transition_oracle_scope_change_request` |
| 2634 | POST | `/api/v1/scope-changes/{request_id}/transition` | `transition_oracle_scope_change_request` |
| 2664 | GET | `/api/v1/oracle/scope/change-requests/{request_id}/decisions` | `list_oracle_scope_change_decisions` |
| 2670 | GET | `/api/v1/scope-changes/{request_id}/decisions` | `list_oracle_scope_change_decisions` |
| 2695 | GET | `/api/v1/oracle/scope/change-requests` | `list_oracle_scope_change_requests` |
| 2714 | GET | `/api/v1/oracle/scope/change-requests/{request_id}` | `get_oracle_scope_change_request` |
| 2736 | GET | `/api/v1/oracle/scope/change-requests/{request_id}/impact` | `get_oracle_scope_change_impact` |
| 2753 | POST | `/api/v1/oracle/scope/change-requests/{request_id}/approve` | `approve_oracle_scope_change_request` |
| 2787 | POST | `/api/v1/oracle/scope/change-requests/{request_id}/reject` | `reject_oracle_scope_change_request` |
| 2814 | GET | `/api/v1/oracle/scope/profiles` | `list_oracle_scope_profiles` |
| 2834 | GET | `/api/v1/oracle/scope/profiles/quota` | `get_oracle_scope_profile_quota` |
| 2850 | GET | `/api/v1/oracle/parameters` | `list_oracle_parameters` |
| 2866 | POST | `/api/v1/oracle/parameters/review` | `oracle_parameter_review` |
| 2881 | PUT | `/api/v1/oracle/parameters/{key}` | `update_oracle_parameter` |
| 2930 | POST | `/api/v1/oracle/parameters/{key}/rollback` | `rollback_oracle_parameter` |
| 2966 | GET | `/api/v1/oracle/parameters/{key}/versions` | `list_oracle_parameter_versions` |
| 2984 | GET | `/api/v1/oracle/scope/profiles/schema` | `get_oracle_scope_profile_schema` |
| 2995 | GET | `/api/v1/oracle/scope/profiles/allocations/proposals` | `list_allocation_proposals_handler` |
| 3015 | POST | `/api/v1/oracle/scope/profiles/allocations/proposals/{proposal_id}/apply` | `apply_allocation_proposal_handler` |
| 3032 | POST | `/api/v1/oracle/scope/profiles/allocations/proposals/{proposal_id}/reject` | `reject_allocation_proposal_handler` |
| 3049 | POST | `/api/v1/oracle/scope/profiles` | `create_oracle_scope_profile` |
| 3075 | POST | `/api/v1/oracle/scope/profiles/{name}/clone` | `clone_oracle_scope_profile` |
| 3101 | PUT | `/api/v1/oracle/scope/profiles/{name}` | `update_oracle_scope_profile` |
| 3133 | DELETE | `/api/v1/oracle/scope/profiles/{name}` | `delete_oracle_scope_profile` |
| 3148 | GET | `/api/v1/oracle/scope/profiles/{name}/activation-preview` | `preview_oracle_scope_profile_activation` |
| 3166 | GET | `/api/v1/oracle/scope/profiles/{name}/timeline` | `get_oracle_scope_profile_timeline` |
| 3187 | POST | `/api/v1/oracle/scope/profiles/{name}/activate` | `activate_oracle_scope_profile` |
| 3238 | GET | `/portfolio` | `portfolio` |
| 3252 | GET | `/messages` | `list_messages` |
| 3292 | GET | `/messages/{message_id}` | `get_message` |
| 3324 | PATCH | `/messages/{message_id}/read` | `mark_read` |
| 3360 | DELETE | `/messages/{message_id}` | `delete_message` |
| 3395 | GET | `/leads` | `list_leads` |
| 3404 | GET | `/leads/stage-count` | `lead_stage_counts` |
| 3419 | GET | `/leads/{lead_id}` | `get_lead` |
| 3428 | GET | `/leads/{lead_id}/score` | `get_lead_score` |
| 3439 | PATCH | `/leads/{lead_id}` | `update_lead_state` |

## Non-decorator route registrations

- **Pythia:** Line 69 registers `app.add_route("/metrics", metrics_handler, include_in_schema=False)`.
- **Hestia:** Line 431 registers `app.add_route("/metrics", metrics_handler, include_in_schema=False)`. Lines 432–437 call `app.include_router(...)` for `sophia_router`, `rag_proxy_router`, `integration_router`, `backup_router`, `secrets_router`, and `admin_router`, in that order. Line 3525 registers `app.add_route("/openapi.json", aggregated_openapi, include_in_schema=False)`.
- **Hestia exception handler:** Line 500, `@app.exception_handler(RequestValidationError)`, is not a route decorator and is excluded from the 147 entries.

## Verification

The route tables were extracted from `origin/main` at `1856fe9`. The inventory contains 8 Pythia rows and 147 Hestia rows, excluding headers. `git diff --check` passed, and `git diff --name-only` listed only `docs/reviews/COM-1288-lead-pipeline-api-routes-review.md`. No source or test files were modified, and no tests were required for this docs-only change.
