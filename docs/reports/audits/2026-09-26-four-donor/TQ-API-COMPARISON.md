# TQ Server — exact API comparison

219 registered routes are reconciled below. Factory and proxy routes retain their factory source rather than inventing handler names. Request-key extraction is supporting evidence, not a complete generated request schema.

## Additional finding: D26-C25

**Managed-operation editing is only partially adapted.** AR has durable plans, worker/reviewer execution, bounded repairs, completion signals and advisory suggestions. Its workflow controller accepts pause/resume/cancel, while TQ also provides explicit checklist refinement, append, reviewer-task acceptance, advisory promotion, operator-change receipts and review/supervisor policy editing. The absence of these exact public controls must not be hidden by generic orchestration parity. B03-08 records a scope-preserving completion path; it does not require copying mutable donor JSON stores or allowing reviewers to grant authority.

## Routes

| Donor route | AR binding / disposition | Work |
|---|---|---|
| `GET /api/agent/status` | orchestrators.chat:send/status/cancel/approve; orchestrators.read:transcript/chat_activity — adapted | B09-03 |
| `GET /api/agent/operations` | orchestrators.read:operations/operation/output/output_evidence; workflow reads — adapted |  |
| `GET /api/agent/slots` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `GET /api/agent/managed` | settings.read/manage; harness settings and routing controls — adapted_with_limits | B00-13 |
| `GET /api/agent/benchmark/suites` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `GET /api/agent/sandbox/backends` | workspace experiments and implementation.search:search/describe; mediated workspace operations — partial | B03-02 |
| `GET /api/agent/worktrees` | workspace experiments and implementation.search:search/describe; mediated workspace operations — partial | B03-02 |
| `GET /api/agent/browser/traces` | browser.control:trace.start/trace.export — adapted |  |
| `GET /api/agent/browser/codegen` | browser.control:codegen.export — adapted |  |
| `GET /api/agent/browser/live/frame` | browser.control:screenshot/interact/session.close/status — partial | B03-03 |
| `GET /api/agent/browser/routes` | browser.control:route.set/status — adapted |  |
| `GET /api/agent/browser/har` | browser.control:har.start/har.export — adapted |  |
| `GET /api/agent/web-adapters` | browser.control:recipe.list/recipe.get/recipe.derive/recipe.preview/plan.compile/plan.preview — adapted_with_limits | B03-03 |
| `GET /api/agent/recipes` | browser.control:recipe.list/recipe.get/recipe.derive/recipe.preview/plan.compile/plan.preview — adapted_with_limits | B03-03 |
| `GET /api/agent/memory-keeper/status` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `GET /api/agent/prm/models` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `GET /api/agent/lora/list` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `GET /api/agent/skill_forge/skills/list` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `GET /api/agent/skills/executable/list` | implementation.search:qualified_skills/donor_behavior_library; published skill routing — partial | B03-01 |
| `GET /api/agent/history` | orchestrators.read:snapshot/capsule/transcript; orchestrators.manage:create/archive_graph/context_checkpoint — adapted_with_limits | B03-02, B09-03 |
| `GET /api/agent/sessions` | orchestrators.read:snapshot/capsule/transcript; orchestrators.manage:create/archive_graph/context_checkpoint — adapted_with_limits | B03-02, B09-03 |
| `GET /api/agent/session-graph/status` | orchestrators.read:snapshot/capsule/transcript; orchestrators.manage:create/archive_graph/context_checkpoint — adapted_with_limits | B03-02, B09-03 |
| `GET /api/agent/session-graph/authority` | orchestrators.read:snapshot/capsule/transcript; orchestrators.manage:create/archive_graph/context_checkpoint — adapted_with_limits | B03-02, B09-03 |
| `GET /api/agent/session-graph/sessions` | orchestrators.read:snapshot/capsule/transcript; orchestrators.manage:create/archive_graph/context_checkpoint — adapted_with_limits | B03-02, B09-03 |
| `GET /api/agent/session-graph/events` | history.search:search/recall/search_execution/recall_execution/status/verify — adapted | B09-05 |
| `GET /api/agent/session-graph/search` | history.search:search/recall/search_execution/recall_execution/status/verify — adapted | B09-05 |
| `GET /api/agent/session-graph/lineage` | history.search:search/recall/search_execution/recall_execution/status/verify — adapted | B09-05 |
| `GET /api/agent/session-graph/children` | history.search:search/recall/search_execution/recall_execution/status/verify — adapted | B09-05 |
| `GET /api/agent/session-graph/context` | history.search:search/recall/search_execution/recall_execution/status/verify — adapted | B09-05 |
| `GET /api/agent/hindsight/status` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `GET /api/agent/hindsight/records` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `GET /api/agent/hindsight/search` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `GET /api/agent/hindsight/relations` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `GET /api/agent/hindsight/recall` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `GET /api/agent/workspaces/status` | workspace experiments and implementation.search:search/describe; mediated workspace operations — partial | B03-02 |
| `GET /api/agent/workspaces/checkpoints` | workspace experiments and implementation.search:search/describe; mediated workspace operations — partial | B03-02 |
| `GET /api/agent/workspaces/experiments` | workspace experiments and implementation.search:search/describe; mediated workspace operations — partial | B03-02 |
| `GET /api/agent/control-plane` | orchestrators.manage:message/message_transition; operation steering and capsule scopes — adapted_with_limits | B03-01, B03-08 |
| `GET /api/agent/kill_switches` | settings.read/manage; harness settings and routing controls — adapted_with_limits | B00-13 |
| `GET /api/agent/tools` | typed application-service registry and mediated tool execution — adapted_with_limits | B03-01, B03-07 |
| `GET /api/agent/slash/list` | implementation.search:qualified_skills/donor_behavior_library; published skill routing — partial | B03-01 |
| `GET /api/agent/self_improve/status` | self_build.manage:assess/propose/prepare/qualify/review/promotion_handoff — adapted |  |
| `GET /api/agent/artifact` | artifacts.read/manage; Canvas managed artifact handoff — adapted_with_limits | B03-05 |
| `GET /api/agent/artifact/inspect` | artifacts.read/manage; Canvas managed artifact handoff — adapted_with_limits | B03-05 |
| `GET /api/agent/config` | settings.read/manage; harness settings and routing controls — adapted_with_limits | B00-13 |
| `GET /api/agent/embeddings` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `GET /api/agent/gates` | canonical approvals and mediated effects — adapted |  |
| `GET /api/agent/gates/stream` | canonical approvals and mediated effects — adapted |  |
| `GET /api/agent/plugins` | typed application-service registry and mediated tool execution — adapted_with_limits | B03-01, B03-07 |
| `GET /api/agent/models` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `GET /api/agent/feedback` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `GET /api/agent/profiles` | implementation.search:qualified_skills/donor_behavior_library; published skill routing — partial | B03-01 |
| `GET /api/agent/profiles/` | implementation.search:qualified_skills/donor_behavior_library; published skill routing — partial | B03-01 |
| `GET /api/agent/tool-formats` | native endpoint structured tool schemas and bounded parser/recovery receipts — adapted | B09-03 |
| `GET /api/agent/tool-format-memory` | native endpoint structured tool schemas and bounded parser/recovery receipts — adapted | B09-03 |
| `GET /api/agent/memory/blocks` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `GET /api/agent/memory/blocks/` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `GET /api/agent/memory/blocks/export` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `GET /api/agent/memory/blocks/by_id/` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `GET /api/agent/memory/compiled` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `GET /api/agent/memory/knowledge` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `GET /api/agent/memory/episodes` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `GET /api/agent/tools/performance` | typed application-service registry and mediated tool execution — adapted_with_limits | B03-01, B03-07 |
| `GET /api/events/stream` | logs.read/stream and operation/workflow event reads — adapted | B03-07 |
| `POST /api/agent/chat` | orchestrators.chat:send/status/cancel/approve; orchestrators.read:transcript/chat_activity — adapted | B09-03 |
| `POST /api/agent/browser/live/control` | browser.control:screenshot/interact/session.close/status — partial | B03-03 |
| `POST /api/agent/operations` | orchestrators.manage:create_operation/run_operation/control_operation/create_workflow/run_workflow/control_workflow — partial | B03-08 |
| `POST /api/agent/cancel` | orchestrators.chat:send/status/cancel/approve; orchestrators.read:transcript/chat_activity — adapted | B09-03 |
| `POST /api/agent/skill_forge/skills/quality` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/skill_forge/skills/status` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/skills/executable/status` | implementation.search:qualified_skills/donor_behavior_library; published skill routing — partial | B03-01 |
| `POST /api/agent/web-adapters/derive` | browser.control:recipe.list/recipe.get/recipe.derive/recipe.preview/plan.compile/plan.preview — adapted_with_limits | B03-03 |
| `POST /api/agent/web-adapters/status` | browser.control:recipe.list/recipe.get/recipe.derive/recipe.preview/plan.compile/plan.preview — adapted_with_limits | B03-03 |
| `POST /api/agent/self_improve/run` | self_build.manage:assess/propose/prepare/qualify/review/promotion_handoff — adapted |  |
| `POST /api/agent/benchmark/seed` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/benchmark/run` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/sessions` | orchestrators.read:snapshot/capsule/transcript; orchestrators.manage:create/archive_graph/context_checkpoint — adapted_with_limits | B03-02, B09-03 |
| `POST /api/agent/session-graph/sessions` | orchestrators.read:snapshot/capsule/transcript; orchestrators.manage:create/archive_graph/context_checkpoint — adapted_with_limits | B03-02, B09-03 |
| `POST /api/agent/session-graph/authority` | orchestrators.read:snapshot/capsule/transcript; orchestrators.manage:create/archive_graph/context_checkpoint — adapted_with_limits | B03-02, B09-03 |
| `POST /api/agent/hindsight` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `POST /api/agent/workspaces` | workspace experiments and implementation.search:search/describe; mediated workspace operations — partial | B03-02 |
| `POST /api/agent/control-plane` | orchestrators.manage:message/message_transition; operation steering and capsule scopes — adapted_with_limits | B03-01, B03-08 |
| `POST /api/agent/sessions/delete` | orchestrators.read:snapshot/capsule/transcript; orchestrators.manage:create/archive_graph/context_checkpoint — adapted_with_limits | B03-02, B09-03 |
| `POST /api/agent/kill_switches/set` | settings.read/manage; harness settings and routing controls — adapted_with_limits | B00-13 |
| `POST /api/agent/config` | settings.read/manage; harness settings and routing controls — adapted_with_limits | B00-13 |
| `POST /api/agent/embeddings` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `POST /api/agent/gate` | canonical approvals and mediated effects — adapted |  |
| `POST /api/agent/plugins` | typed application-service registry and mediated tool execution — adapted_with_limits | B03-01, B03-07 |
| `POST /api/agent/feedback` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/profiles` | implementation.search:qualified_skills/donor_behavior_library; published skill routing — partial | B03-01 |
| `POST /api/agent/tool/call` | typed application-service registry and mediated tool execution — adapted_with_limits | B03-01, B03-07 |
| `POST /api/agent/tool-format-memory/forget` | native endpoint structured tool schemas and bounded parser/recovery receipts — adapted | B09-03 |
| `POST /api/agent/memory/blocks` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `POST /api/agent/memory/blocks/delete` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `POST /api/agent/memory/knowledge` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `POST /api/agent/episodes/from_claude_code` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `POST /api/agent/rag/gc` | history.search:memory_search/memory_get/memory_usage/memory_cleanup_preview; orchestrators.manage:memory_save/memory_archive/memory_cleanup — intentional_authority_adaptation | B03-01 |
| `POST /api/agent/tools/optimize` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/prm/train` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/prm/activate` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/lora/prepare-data` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/lora/register` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/lora/ab-test` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/lora/activate` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/tot/run` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/blackboard/run` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/leadteam/run` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/skill_forge/run` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/dual_system/run` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/triad/run` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/committee/run` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/debate/run` | preserved donor research; no required public production route — deferred_by_scope | B03-01 |
| `POST /api/agent/skill_library/search` | implementation.search:qualified_skills/donor_behavior_library; published skill routing — partial | B03-01 |
| `POST /api/agent/skill_library/reindex` | implementation.search:qualified_skills/donor_behavior_library; published skill routing — partial | B03-01 |
| `GET /api/connectors/status` | connectors.read/manage:status/audit/begin/flow/cancel_flow/connect_token/set_policy/health/disconnect — adapted | B10-01 |
| `GET /api/connectors/flow` | connectors.read/manage:status/audit/begin/flow/cancel_flow/connect_token/set_policy/health/disconnect — adapted | B10-01 |
| `GET /api/connectors/audit` | connectors.read/manage:status/audit/begin/flow/cancel_flow/connect_token/set_policy/health/disconnect — adapted | B10-01 |
| `POST /api/connectors/action` | connectors.read/manage:status/audit/begin/flow/cancel_flow/connect_token/set_policy/health/disconnect — adapted | B10-01 |
| `GET /api/remote/providers` | /models/fleet endpoints.status/update/remove/credential_save/credential_remove; endpoint routes — adapted | B09-03 |
| `GET /api/remote/credentials` | /models/fleet endpoints.status/update/remove/credential_save/credential_remove; endpoint routes — adapted | B09-03 |
| `GET /api/remote/models` | /models/fleet endpoints.status/update/remove/credential_save/credential_remove; endpoint routes — adapted | B09-03 |
| `GET /api/remote/lmstudio/hardware` | LM Studio SDK lifecycle, hardware/config/status; endpoint API inference — adapted_with_limits | B02-03 |
| `GET /api/remote/runtime/status` | managed native CLI runtime status/update/authentication and provider execution — adapted | B09-03 |
| `GET /api/remote/runtime/update-status` | managed native CLI runtime status/update/authentication and provider execution — adapted | B09-03 |
| `GET /api/remote/workspace/status` | workspace experiments and implementation.search:search/describe; mediated workspace operations — partial | B03-02 |
| `GET /api/remote/workspace/search` | workspace experiments and implementation.search:search/describe; mediated workspace operations — partial | B03-02 |
| `GET /api/remote/workspace/describe` | workspace experiments and implementation.search:search/describe; mediated workspace operations — partial | B03-02 |
| `POST /api/remote/credentials/save` | /models/fleet endpoints.status/update/remove/credential_save/credential_remove; endpoint routes — adapted | B09-03 |
| `POST /api/remote/credentials/delete` | /models/fleet endpoints.status/update/remove/credential_save/credential_remove; endpoint routes — adapted | B09-03 |
| `POST /api/remote/credentials/test` | /models/fleet endpoints.status/update/remove/credential_save/credential_remove; endpoint routes — adapted | B09-03 |
| `POST /api/remote/runtime/import-session` | managed native CLI runtime status/update/authentication and provider execution — adapted | B09-03 |
| `POST /api/remote/runtime/logout` | managed native CLI runtime status/update/authentication and provider execution — adapted | B09-03 |
| `POST /api/remote/runtime/update` | managed native CLI runtime status/update/authentication and provider execution — adapted | B09-03 |
| `POST /api/remote/runtime/delegate` | managed native CLI runtime status/update/authentication and provider execution — adapted | B09-03 |
| `GET /api/remote/status` | /models/fleet endpoints.status/update/remove/credential_save/credential_remove; endpoint routes — adapted | B09-03 |
| `POST /api/remote/start` | /models/fleet endpoints.status/update/remove/credential_save/credential_remove; endpoint routes — adapted | B09-03 |
| `POST /api/remote/stop` | /models/fleet endpoints.status/update/remove/credential_save/credential_remove; endpoint routes — adapted | B09-03 |
| `GET /api/fleet/list` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `GET /api/fleet/status` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `GET /api/fleet/inventory` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `GET /api/fleet/presets` | versioned fleet presets and typed load requests — adapted_with_limits | B02-04 |
| `GET /api/fleet/trust_remote_code/status` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `POST /api/fleet/load` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `POST /api/fleet/load_preset` | versioned fleet presets and typed load requests — adapted_with_limits | B02-04 |
| `POST /api/fleet/unload` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `POST /api/fleet/presets` | versioned fleet presets and typed load requests — adapted_with_limits | B02-04 |
| `POST /api/fleet/clear_cache` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `POST /api/fleet/adopt_orphans` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `GET /api/hub/search` | model_hub.read:search/info — adapted_with_limits | B02-05 |
| `GET /api/hub/files/` | model_hub.read:search/info — adapted_with_limits | B02-05 |
| `GET /api/hub/info/` | model_hub.read:search/info — adapted_with_limits | B02-05 |
| `GET /api/hub/readme/` | model_hub.read:search/info — adapted_with_limits | B02-05 |
| `GET /api/hub/downloads` | model_hub.read:download_review/downloads/inventory; model_hub.manage:download/cancel — adapted_with_limits | B02-05, B09-02 |
| `POST /api/hub/download` | model_hub.read:download_review/downloads/inventory; model_hub.manage:download/cancel — adapted_with_limits | B02-05, B09-02 |
| `POST /api/hub/download-all` | model_hub.read:download_review/downloads/inventory; model_hub.manage:download/cancel — adapted_with_limits | B02-05, B09-02 |
| `POST /api/hub/download-url` | model_hub.read:download_review/downloads/inventory; model_hub.manage:download/cancel — adapted_with_limits | B02-05, B09-02 |
| `POST /api/hub/cancel` | model_hub.read:download_review/downloads/inventory; model_hub.manage:download/cancel — adapted_with_limits | B02-05, B09-02 |
| `GET /` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /ui` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /favicon.ico` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /api/gpus` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /api/gpus/stream` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /api/ports/used` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /api/live` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /api/health` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /api/system/doctor` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /api/system/recovery` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /api/system/preflight` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /api/presets` | versioned fleet presets and typed load requests — adapted_with_limits | B02-04 |
| `GET /api/tq/methods` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /api/tq/presets` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /api/models/inspect` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /api/system/docs` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /api/system/docs/get` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /static/` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `POST /api/presets/save` | versioned fleet presets and typed load requests — adapted_with_limits | B02-04 |
| `POST /api/system/recover` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `POST /api/shutdown` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `POST /api/exec` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `POST /api/tq/plan` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /api/vllm/models` | model_hub.read:inventory; managed model metadata and fleet catalog — adapted_with_limits | B02-05 |
| `GET /api/vllm/ls` | model_hub.read:inventory; managed model metadata and fleet catalog — adapted_with_limits | B02-05 |
| `GET /api/vllm/model-ctx` | model_hub.read:inventory; managed model metadata and fleet catalog — adapted_with_limits | B02-05 |
| `GET /api/vllm/usage` | model_hub.read:inventory; managed model metadata and fleet catalog — adapted_with_limits | B02-05 |
| `GET /api/vllm/recipe-match` | versioned fleet presets and typed load requests — adapted_with_limits | B02-04 |
| `POST /api/vllm/delete` | model_hub.read:inventory; managed model metadata and fleet catalog — adapted_with_limits | B02-05 |
| `GET /api/vllm/updates` | components catalog/review/acquire/install/verify/enable/release; native runtime updates — adapted | B09-01 |
| `GET /api/vllm/update/status` | components catalog/review/acquire/install/verify/enable/release; native runtime updates — adapted | B09-01 |
| `GET /api/vllm/installed` | components catalog/review/acquire/install/verify/enable/release; native runtime updates — adapted | B09-01 |
| `POST /api/vllm/update` | components catalog/review/acquire/install/verify/enable/release; native runtime updates — adapted | B09-01 |
| `POST /api/vllm/setup` | components catalog/review/acquire/install/verify/enable/release; native runtime updates — adapted | B09-01 |
| `GET /api/llama/models` | model_hub.read:inventory; managed model metadata and fleet catalog — adapted_with_limits | B02-05 |
| `GET /api/llama/ls` | model_hub.read:inventory; managed model metadata and fleet catalog — adapted_with_limits | B02-05 |
| `GET /api/llama/model-ctx` | model_hub.read:inventory; managed model metadata and fleet catalog — adapted_with_limits | B02-05 |
| `GET /api/llama/model-meta` | model_hub.read:inventory; managed model metadata and fleet catalog — adapted_with_limits | B02-05 |
| `GET /api/llama/usage` | model_hub.read:inventory; managed model metadata and fleet catalog — adapted_with_limits | B02-05 |
| `GET /api/llama/recipe-match` | versioned fleet presets and typed load requests — adapted_with_limits | B02-04 |
| `POST /api/llama/delete` | model_hub.read:inventory; managed model metadata and fleet catalog — adapted_with_limits | B02-05 |
| `GET /api/llama/updates` | components catalog/review/acquire/install/verify/enable/release; native runtime updates — adapted | B09-01 |
| `GET /api/llama/update/status` | components catalog/review/acquire/install/verify/enable/release; native runtime updates — adapted | B09-01 |
| `POST /api/llama/update` | components catalog/review/acquire/install/verify/enable/release; native runtime updates — adapted | B09-01 |
| `GET /api/llama/status` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `GET /api/llama/log/` | operation logs and model fleet diagnostics — partial | B03-07 |
| `GET /api/llama/stream/` | operation logs and model fleet diagnostics — partial | B03-07 |
| `POST /api/llama/start` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `POST /api/llama/stop` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `GET /api/vllm/status` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `GET /api/vllm/log/` | operation logs and model fleet diagnostics — partial | B03-07 |
| `GET /api/vllm/stream/` | operation logs and model fleet diagnostics — partial | B03-07 |
| `POST /api/vllm/start` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `POST /api/vllm/stop` | /models/fleet load review/confirm, status, release and resource reservations — adapted_with_limits | B02-01, B02-02, B02-04 |
| `GET /api/llama/proxy/` | model-provider native/hosted API calls and native CLI adapter — intentional_typed_boundary |  |
| `POST /api/llama/proxy/` | model-provider native/hosted API calls and native CLI adapter — intentional_typed_boundary |  |
| `GET /api/vllm/proxy/` | model-provider native/hosted API calls and native CLI adapter — intentional_typed_boundary |  |
| `POST /api/vllm/proxy/` | model-provider native/hosted API calls and native CLI adapter — intentional_typed_boundary |  |
| `GET /api/remote/proxy/` | model-provider native/hosted API calls and native CLI adapter — intentional_typed_boundary |  |
| `POST /api/remote/proxy/` | model-provider native/hosted API calls and native CLI adapter — intentional_typed_boundary |  |
| `GET /api/capabilities` | product state/resource diagnostics, guardian health/shutdown and managed repair — adapted_with_limits | B03-07, B02-04 |
| `GET /api/vllm/metadata_status/` | model_hub.read:inventory; managed model metadata and fleet catalog — adapted_with_limits | B02-05 |

## Semantic notes

- **chat**: Donor message/profile/port/images/reasoning/session/workspace become identity-bound capsule routing, CAS inputs, bounded context and durable chat/activity receipts. Existing CLI, hosted and native paths share mediated effects. Source wiring is not a fresh model qualification. Sources: `src/agent_rocko/orchestrator_application_services.py`, `src/agent_rocko/model_harness_runtime.py`.
- **operation-read**: Operation and workflow journals replace the donor managed-operation JSON. Read outputs, assignments and evidence separately; compact status is not the full transcript. Sources: `src/agent_rocko/orchestrator_application_services.py`, `src/agent_rocko/orchestrator_fabric.py`.
- **operation-edit**: Pause/resume/cancel, operation steering, immutable plans, bounded repair/review rounds and advisory suggested_tasks exist. Donor update_contract, refine/append/update_checklist, accept_review_tasks, promote_advisory, operator-change receipts and editable review/supervisor policy are NOT all represented by these controls. AR workflow control only accepts pause/resume/cancel; recommendations cannot silently expand authority. B03-08 requires explicit scope-preserving plan revision/acceptance or a justified disposition for each useful action. Sources: `src/agent_rocko/orchestrator_application_services.py`, `src/agent_rocko/orchestrator_fabric.py`, `src/agent_rocko/orchestration_workflow_journal.py`, `src/agent_rocko/orchestration_review.py`.
- **sessions**: Capsules and durable history replace mutable donor session files. Fresh creation, context checkpoints and archives are distinct from irreversible purge. Donor fork_conversation/fork_experiment/resume_summary/sterile and authority advancement require exact migration/disposition under context/workspace scope, not matching URL names. Sources: `src/agent_rocko/orchestrator_application_services.py`, `src/agent_rocko/orchestrator_fabric.py`.
- **history**: Permission-scoped durable conversation and execution archives, lineage/capsule context and bounded result pages replace session graph search. Archive is separate from the active compacted prompt. No compulsory global embedding service. Sources: `src/agent_rocko/orchestrator_application_services.py`, `src/agent_rocko/execution_archive.py`.
- **memory**: Retain user-approved permission-scoped memory. Donor blocks, compiled profiles, temporal knowledge/episodes and Hindsight semantic collections are not a second global memory authority. Import/export/feedback-specific interfaces require a disposition if used; scope and provenance may not be bypassed by raw block writes or foreign CLI transcripts. Sources: `src/agent_rocko/capsule_memory.py`, `src/agent_rocko/orchestrator_application_services.py`.
- **workspace**: Checkpoint capture/compare, experiment/promotion review and implementation indexing are retained through owned workspaces. Donor arbitrary host paths and preview server are not equivalent; preview was explicitly rejected. Donor project-wide search/describe/run/debug remains B03-02, separate from self-repository search. Sources: `src/agent_rocko/workspace_experiment_application_services.py`, `src/agent_rocko/self_build_workspace.py`, `src/agent_rocko/orchestrator_application_services.py`.
- **directives**: Cross-chat directives must obey capsule grants and owner scope. Donor global broadcast/directive persistence is not permission to inject instructions into unrelated AR sessions. Exact useful conversation-control behavior belongs to the assistant routing review. Sources: `src/agent_rocko/orchestrator_application_services.py`, `src/agent_rocko/agent_graph_contracts.py`.
- **browser-trace**: Owned trace artifacts replace donor session paths; bounded browser session identity and grants are required. Sources: `src/agent_rocko/browser_control.py`.
- **browser-har**: Owned HAR artifacts and request redaction replace raw host HAR paths. Sources: `src/agent_rocko/browser_control.py`.
- **browser-codegen**: Action journal export replaces donor codegen path access; generated text is evidence, not automatic execution. Sources: `src/agent_rocko/browser_control.py`.
- **browser-routes**: Typed owned route interception replaces arbitrary donor session hooks. Sources: `src/agent_rocko/browser_control.py`.
- **browser-live**: Snapshots and typed interactions exist; donor live frame/control is not proof of streamed visual grounding or OCR. B03-03 owns grounded input and exact UI handoff. Sources: `src/agent_rocko/browser_control.py`, `src/agent_rocko/ui/canvas-browser-tools.js`.
- **browser-adapter**: Donor HAR/codegen-derived web adapters become reviewed declarative recipes. Donor arbitrary executable adapter promotion is not automatic execution authority. Sources: `src/agent_rocko/browser_recipes.py`, `src/agent_rocko/browser_control.py`.
- **profiles**: 59 profile and 18 maintained-skill source matches establish preservation, not all profile tool floors or dynamic YAML CRUD. Production profile/skill tooling remains explicit B03-01. Sources: `src/agent_rocko/agent_skill_packages.py`, `src/agent_rocko/published_skill_routing.py`, `src/agent_rocko/published_skill_route_application_services.py`.
- **tools**: List/call tools through schema, allowlist, effect and permission gates; donor plugin arbitrary URL/header/executable registration is not copied as a bypass. Qualified skill/tool acquisition remains reviewed. Sources: `src/agent_rocko/mediated_application_services.py`, `src/agent_rocko/mediated_tool_execution.py`.
- **format**: Donor remembered tool-format overrides become endpoint capability/parser handling; no raw global format-memory override route is required. Recovery limits remain independently qualified. Sources: `src/agent_rocko/model_provider.py`, `src/agent_rocko/provider_failure_receipts.py`.
- **settings**: Typed versioned settings replace mutable process-wide _agent_config/environment switches and managed-key flags. Do not silently accept unknown settings or inherit experimental kill-switches. Exact useful numeric/routing controls are audited separately. Sources: `src/agent_rocko/settings_application_services.py`, `src/agent_rocko/harness_settings.py`.
- **gates**: Donor gate approve/reject/message and SSE map to exact AR approvals and durable events. Never allow an advisory reviewer to grant effect authority. Sources: `src/agent_rocko/control_application_services.py`, `src/agent_rocko/orchestrator_application_services.py`.
- **events**: Bounded sanitized operation records, cursor backfill and lifecycle observations replace donor UI SSE. Raw child stdout is a separate diagnostic surface. Sources: `src/agent_rocko/log_application_services.py`.
- **artifact**: Managed immutable artifacts replace donor arbitrary workspace path serving; MIME and size bounds and ownership apply. Canvas owned-URL handoff remains independently tracked. Sources: `src/agent_rocko/product_application_services.py`, `src/agent_rocko/canvas_application_services.py`.
- **self-build**: Sealed candidates, deterministic provenance, exact review and guardian-owned promotion replace experimental self_improve endpoints. No automatic activation implied. Sources: `src/agent_rocko/orchestrator_application_services.py`.
- **research**: Benchmark/PRM/LoRA training, ToT, blackboard, committee, debate, triad, dual-system, SkillForge, feedback learning and optimizer dashboards are preserved research. They do not establish production model capability and are not hidden missing mandatory ports. Sources: `config/product/harness-library/required-tool-semantic-dispositions.json`.
- **connector**: Token import, browser/device authorization, policy and audit are owned and secret-filtered. Donor raw refresh/client-secret controls map only to supported provider flows; disconnect/expiry source fixes still need delivery. Sources: `src/agent_rocko/connector_application_services.py`.
- **endpoint**: Exact provider/base URL credential binding, context capacity and concurrency/routing replace donor remote proxy service ports. Request inference uses endpoint API; credentials are not ordinary settings. CLI and LM Studio lifecycle remain distinct. Sources: `src/agent_rocko/ui/endpoint-settings.js`, `src/agent_rocko/provider_credentials.py`, `src/agent_rocko/model_provider.py`.
- **cli**: AR owns CLI install/update-at-startup, imported authorization, reasoning/service-tier configuration and delegated calls. Donor runtime-import/logout/delegate are not generic endpoint inference. Execution still goes through effect and scope controls. Sources: `src/agent_rocko/native_cli_runtime.py`, `src/agent_rocko/native_cli_provider.py`, `src/agent_rocko/ui/model-workspaces.js`.
- **lmstudio**: Public SDK fields are mapped; the donor private SDK parallel-session/unified-KV/physical-batch extensions are explicitly unsupported, not quietly advertised. One active request per owned instance unless capability is established. Sources: `src/agent_rocko/ui/lm-studio-workspace.js`.
- **fleet**: Managed content binding, UUID placement, owned ports, context/slots/cache and exact approved load replace raw model paths/extra_args. llama projector and vLLM multimodal fields remain B02-01/02. Unowned process adoption is not silently allowed. Sources: `src/agent_rocko/inference_model_fleet.py`, `src/agent_rocko/ui/model-workspaces.js`.
- **presets**: AR has qualified catalog presets and caller-supplied model bindings. Donor editable fleet/config preset blobs and model recipe matching are not automatically equivalent to a fixed catalog; exact user save/load behavior needs B02-04 disposition. Sources: `src/agent_rocko/inference_fleet_presets.py`, `src/agent_rocko/ui/model-workspaces.js`.
- **hub-search**: info returns repository files/metadata. Search query/type/sort/limit retained; README viewing and arbitrary direct URL destination support require B02-05 disposition. There is NO repository_files action. Sources: `src/agent_rocko/model_hub_application_services.py`, `src/agent_rocko/model_hub.py`.
- **hub-download**: Exact selected filenames or reviewed snapshot use the shared cache and bounded download queue, cancellation and HF credentials. Donor arbitrary dest/distro/direct URL is narrowed. Downloaded files are not automatically engine-registered or loaded. Sources: `src/agent_rocko/model_hub_application_services.py`, `src/agent_rocko/model_hub.py`.
- **models**: Managed-content inventories replace arbitrary host directory browsing. Context metadata/usage are load inputs, not inferred from filename alone. Removal needs reference/lease protection; donor raw model-delete is not a safe drop-in. Sources: `src/agent_rocko/model_hub.py`, `src/agent_rocko/inference_model_contracts.py`.
- **runtime-install**: Owned immutable component versions replace in-place pip/source updater commands. Preserve user-requested CLI startup updates; no stale static CLI pin. Stock/Buun only; source comparison authorizes no extra fork or download. Sources: `src/agent_rocko/component_application_services.py`, `src/agent_rocko/native_cli_runtime.py`.
- **engine-logs**: Operation events do not provide donor per-worker tail/stream stdout/stderr. TQ runtime debug/log controls need bounded engine-tail exposure or explicit disposition; do not reopen a second log authority. Sources: `src/agent_rocko/log_application_services.py`, `src/agent_rocko/inference_fleet_status.py`.
- **proxy**: Raw arbitrary private-server path proxy is replaced with supported inference request schemas and owned endpoints; no requirement to expose every upstream server URL. Sources: `src/agent_rocko/model_provider.py`, `src/agent_rocko/native_cli_provider.py`.
- **system**: GPU, ports, live health, doctor/preflight and recovery use owned host/runtime/resource authorities. Unrestricted host exec is intentionally narrowed to mediated workspace commands. Donor separate static shell/docs are not a second app. Capacity advice/TurboQuant presets need accurate hardware limits, not copied optimistic estimates. Sources: `src/agent_rocko/product_state_domain_providers.py`, `src/agent_rocko/guardian_runtime.py`, `src/agent_rocko/resource_governed_execution.py`.
