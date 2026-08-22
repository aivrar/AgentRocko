# TQ Server — complete surface catalog

Companion to [01-TQ_Server.md](../01-TQ_Server.md).

**Env vars (complete encyclopedia):**
`E:\linux\template\app\apps\TQ_Server\docs\env_vars.md` — every `TQ_*`,
`BRIDGE_*`, `LLAMA_*`, `VLLM_*`. Do not invent flags; read that file.
Verified by `tests/test_m03_env_var_docs.py`.

**All `##` sections in `docs/env_vars.md` (100 headings, file is ~4k lines):**

Auth/bind; External connectors; Distro/layout; vLLM version selection;
Wave 1 foundations; Proxy; Service lifecycle; Fleet controller;
Hub/downloads; SSRF/web; Workflow engine; Orchestrator/pool;
Memory/RAG/embeddings; Agent loop/pool/model; Bridge HTTP server;
Evolution/scoring; Browser tools; Derived web adapters; Shell/file tools;
Tool registry & retry; Telemetry; NLP; Image tools; Screenshot reaper;
bridge_common/system; bridge_agent; Model tools; Sandbox;
Live-bridge/vLLM runtime; Wave 3 Providers/credentials/budget;
Wave 4 Peers/checkpoints/async; Native CLI delegation helper;
Wave 5 Gauntlet/scorecards; Wave 6 Named peers; Wave 6.C Critic+Red-Teamer;
Wave 7.G1–G7 browser (snapshot, act/extract, action cache, auto-vision,
tabs, downloads); Wave 8 H1/H15/H13/H2/H5/H16/H25 (grammar, HyDE,
few-shot, CoVe, Reflexion, citations, prefix cache);
Wave 9 H21/J8/J7/I6/H10/H11/H20/H17 (reflection, memory blocks,
sleep-time, memory-keeper, LoRA, PRM train/score, tool optimize);
Wave 10 I4/I12/I11/I16/I14/I15/H6/H7/J6/I7-I8-I10 (ToT, blackboard,
lead-team, skill-forge, dual-system, triad, committee, debate,
skill library, archivist/narrator/pre-mortem);
Wave 11 J20/G10/H29/I17-I19/J22/J21/J19/J17/H9/H8/J27/J12/J13/Sprint D
(lazy tools, snapshot YAML, Hermes rescue, test/docs/meta peers,
managed settings, interrupt, compact, plan mode, speculator, cascade,
drift, sandbox backends, worktrees, recipes);
W6 write-prefix allowlist; J11 USER.md; J18 auto-mode; H18 dynamic
few-shot; G8 HAR; G9 mobile; G13 pixel-agent; G11 traces; G12 codegen;
J14 gRPC; J23 harness benchmarks; Additional runtime index; Lockfile;
M-05 engine SHA pins; B-45 vLLM patch manifest; Tool cancellation;
B-09 trust_remote_code; Validating the surface; Quality stack reference;
Additional configuration inventory.

The file is the pin. `test_m03_env_var_docs.py` fails if a `TQ_*` is
read in code but missing from that document.

**Module inventory (generated):**
`E:\linux\template\app\apps\TQ_Server\app_modules_inventory.md`
(109 agent modules, 58 profiles). Regenerate with
`tools/gen_module_inventory.py`.

**HTTP (every registered path):**
[TQ-HTTP-COMPLETE.md](TQ-HTTP-COMPLETE.md) — extracted from each
`register(ctx)` table. There is no OpenAPI file.

Public GET (no auth): `/`, `/ui`, `/api/live`, `/favicon.ico`.
Everything else: `Authorization: Bearer <TQ_AUTH_TOKEN>`. CSRF on
mutating POST. Body cap `TQ_MAX_BODY_BYTES` (10 MiB).

---

## HTTP families (operator + peer)

| Family | Paths |
| --- | --- |
| Live | `GET /api/live` `/api/health` `/api/capabilities` `/api/gpus` `/api/gpus/stream` |
| Fleet | `POST /api/fleet/load` `/unload` ; `GET /api/fleet/status` |
| llama | `GET /api/llama/status` ; `POST /api/llama/start` `/stop` ; proxy `/api/llama/proxy/{port}/…` |
| vLLM | `GET /api/vllm/status` ; `POST /api/vllm/start` `/stop` ; proxy `/api/vllm/proxy/{port}/…` ; SSE `/api/vllm/metadata_status/{model_path}` |
| Hub | `GET /api/hub/info/{owner}/{repo}` `/files/{owner}/{repo}` + search/download |
| Remote | `/api/remote/providers` `/credentials` `/credentials/test` `/models` `/status` `/start` `/proxy/{port}/v1/{models,chat/completions,embeddings}` |
| Remote workspace | `/api/remote/workspace/{status,search,describe}` (409 if index not ready) |
| Agent chat | `POST /api/agent/chat` (SSE: delta, tool_call, final, error) ; `POST /api/agent/tool/call` ; `POST /api/chat` |
| Operations | `GET/POST /api/agent/operations` |
| Session graph | `/api/agent/session-graph/{status,sessions,events,search,lineage,context,authority}` |
| Hindsight | `/api/agent/hindsight` + `/status` `/records` `/search` `/recall` |
| Workspaces | `/api/agent/workspaces` `/status` `/checkpoints` `/experiments` |
| Control plane | `GET/POST /api/agent/control-plane` |
| Gates | `GET /api/agent/gates/stream` |
| RAG | `POST /api/agent/rag/gc` |
| Connectors | `/api/connectors/{status,flow,audit,action}` |
| Logs | `GET /api/logs/{instId}/stream` |
| Events | `GET /api/events/stream` |
| Shutdown | `POST /api/shutdown` |
| Native delegate | `POST /api/remote/runtime/delegate` (special-cased) |

Fleet load fields: `model, gpu, engine, ctx_size, capabilities, quantization, kv_cache_dtype, dtype, max_num_seqs, gpu_memory_utilization, enforce_eager, mmproj, tool_parser, reasoning, reasoning_budget, runtime_build, trust_remote_code, prefix_caching, extra_args, stack`.

---

## Agent modules (109) — one line each

**Loop / routing:** `agent_loop` turn loop; `agent_router` capability route; `agent_dispatch` tool dispatch; `agent_orchestrator` multi-agent; `agent_pool` worker pool; `agent_model` endpoint bind; `agent_model_capabilities` caps; `agent_profile` profile load; `bridge_agent` HTTP chat; `bridge_grpc` gRPC.

**Multi-agent:** `agent_cascade`, `agent_committee`, `agent_debate`, `agent_dual_system`, `agent_triad`, `agent_tot_branching`, `agent_leadteam`, `agent_blackboard`, `agent_speculator`, `agent_peers`, `fleet_team_control`.

**Reasoning:** `reasoning_policy`, `reasoning_allocation`, `agent_auto_mode`, `agent_plan_mode`, `agent_compact`, `agent_grammar`.

**Memory / learn:** `agent_memory`, `agent_rag`, `agent_embeddings`, `agent_embedding_indexes`, `agent_nlp`, `agent_prm`, `agent_prm_trainer`, `agent_lora_pipeline`, `hindsight_memory`, `hindsight_memory_api`, `hindsight_context`, `agent_trajectory`, `agent_trajectory_retrieval`, `agent_dynamic_few_shot`, `agent_evolution`, `agent_user_modeling`, `scorecard_store`, `self_improvement_scheduler`.

**Skills / tools:** `agent_tools`, `agent_skill_router`, `agent_skill_library`, `agent_skill_forge`, `agent_toolmaker`, `agent_tool_optimizer`, `agent_tool_format_memory`, `agent_strategy_tools`, `maintained_skill_router`, `skill_imports` (standalone).

**Sandbox / git:** `agent_sandbox`, `agent_sandbox_backends`, `agent_sandbox_shell`, `agent_worktrees`, `workspace_control`, `workspace_control_api`, `workspace_control_tools`, `workspace_checkpoints`, `workspace_index`, `workspace_promotions`, `managed_git_publication`, `checkpoint_store`.

**Conversation:** `conversation_authority`, `conversation_control`, `conversation_control_api`, `conversation_control_tools`, `conversation_history`, `conversation_history_api`, `conversation_history_migration`, `conversation_history_runtime`, `conversation_sessions`, `session_lifecycle`.

**Safety / ops:** `constitutional_rules`, `prompt_safety`, `kill_switches`, `resource_guard`, `agent_permissions`, `agent_cancellation_registry`, `managed_operations`, `agent_managed_settings`, `agent_middleware`, `agent_config`, `agent_errors`, `agent_history`, `agent_context`, `agent_tasks`, `agent_telemetry`, `agent_workflows`, `agent_builder`, `agent_plugins`, `agent_benchmark_suites`, `sequence_slot_pool`, `gauntlet_probes`, `slash_commands`, `strategy_base`.

**Peers / specialists:** `cartographer`, `code_reviewer_peer`, `red_teamer_peer`, `artifact_verification_web`, `browser_launcher`, `agent_pixel_grounding`, `native_delegation_contract`.

**Entrypoints:** `agent_mcp_server` (stdio MCP), `native_delegation_mcp_server`.

---

## 59 profiles

Live source has **59** markdown profiles (was 58). Extra:
`communications-specialist`. Full `tool_filter_floor` + allow/deny for
every profile: [TQ-PROFILE-FLOORS.md](TQ-PROFILE-FLOORS.md).
First-party test names: [TQ-TESTS.md](TQ-TESTS.md).
Live `/opt/models` + torch/vLLM: [LIVE-VHDX.md](LIVE-VHDX.md).

`advisory-reviewer`, `app-builder`, `audio-creator`, `blackboard-synthesizer`,
`browser-agent`, `cartographer`, `code-reviewer`, `code-reviewer-peer`,
`coder-worker`, `coding-repair`, `comfyui-specialist`, `communications-specialist`, `compact-coder-worker`,
`constitutional-test`, `critic-agent`, `default`, `free-first-coder`,
`free-first-general`, `gameplay-engineer`, `github-specialist`, `h7-debater`,
`i10-pre-mortem`, `i15-auditor`, `i15-planner`, `i17-test-engineer`,
`i18-docs-gardener`, `i19-meta-reviewer`, `i7-archivist`, `i8-narrator`,
`image-creator`, `integration-reviewer`, `lead-teammate-lead`,
`mail-specialist`, `media-asset-specialist`, `memory-keeper-agent`,
`model-evaluator`, `model-qualification-worker`, `omni-technical-specialist`,
`orchestrator`, `pixel-agent`, `real-media-specialist`, `receipt-reviewer`,
`red-teamer-peer`, `repository-architect`, `security-auditor`,
`speech-specialist`, `state-persistence-engineer`, `system1-fast`,
`system2-slow`, `test-engineer`, `tool-reviewer-agent`, `tot-judge`,
`ui-ux-implementer`, `verification-runner`, `video-creator`,
`video-editor-specialist`, `video-editor-technical-specialist`,
`vision-agent`, `web-automation-builder`.

Suite specialists that **must** keep their tool floors:
`orchestrator`, `speech-specialist`, `omni-technical-specialist`,
`comfyui-specialist`, `video-editor-specialist`,
`video-editor-technical-specialist`, `audio-creator`, `image-creator`,
`video-creator`, `real-media-specialist`.

---

## Curated skills (33 JSON, immutable)

`bootstrap_private_github_repository`, `comfy_assess_status`,
`comfy_compile_workflow`, `comfy_control_execution`, `comfy_discover_assets`,
`comfy_maintain_installation`, `comfy_manage_instance`, `comfy_manage_output`,
`comfy_manage_workflow`, `comfy_stage_input`, `comfy_watch_preview`,
`compile_video_project`, `create_or_transcribe_speech`, `create_video_media`,
`find_real_media`, `inspect_github_ci`, `inspect_github_communications`,
`inspect_github_security`, `maintain_github_repository`,
`manage_video_editor_project`, `manage_workspace_branch`,
`omni_create_audio`, `operate_mediabuddy_endpoint`, `operate_omni_endpoint`,
`operate_tts_endpoint`, `operate_video_editor_endpoint`,
`oversee_conversations`, `publish_approved_git_branch`,
`review_github_pull_request`, `review_workspace_promotion`,
`use_communications_connection`, `use_github_connection`,
`use_mail_connection`.

## Native skills (17 packages)

`api-contract-review`, `completion-gap-review`, `exact-verification`,
`fleet-team-control`, `github-actions-operations`, `github-communications`,
`github-pull-request-lifecycle`, `github-repository-maintenance`,
`github-security-triage`, `inspect-connector-readiness`, `reasoning-routing`,
`repository-reconnaissance`, `safety-boundary-audit`, `tq-self-development`,
`use-communications-connection`, `use-mail-connection`,
`web-research-and-automation`.

---

## `tools/` product modules

`builtin` FS/shell; `browser_*` Camoufox; `web` + `web_search_*` (32 engines);
`canvas_tools`; `media_mesh_tools`; `app_capability_tools`;
`creator_suite_tools` + `creator_suite_contracts` + `creator_media_tools`;
`comfyui_tools` + `comfyui_compiler`; `suite_app_runtime_tools`;
`connector_tools`; `braveauto_tools`; `memory_tools`; `model_query`;
`model_compare`; `image_tools`; `workspace_index_tools`;
`typed_artifact_tools`; `diary_tools`; `system_tools`; `time`;
`gen_module_inventory`; `generated/*`.

---

## Tests

**Deterministic:** `tests/test_*.py` — **569** first-party files.
**Opt-in live/UI:** `tests/live_*.py` — **105** files. Do not run as
default CI. Complete names: [TQ-TESTS.md](TQ-TESTS.md).

**Foundation gate:** `scripts/phase0_verify.py` +
`tests/test_m02_lockfile.py` + `tests/test_phase0_foundation.py` +
`tests/test_m03_env_var_docs.py`.

`tq_eval` tests are isolated; production must not import `tq_eval`.

---

## `tq_coding/` file map (verified coding workflow)

Snapshot/map: `snapshot.py`, `snapshot_io.py`, `snapshot_contracts.py`,
`snapshot_artifacts.py`, `mapping.py`, `mapping_analysis.py`,
`mapping_artifacts.py`, `mapping_contracts.py`, `mapping_languages.py`,
`mapping_selection_contracts.py`.

Work: `work_contracts.py`, `work_planning.py`, `work_artifacts.py`,
`activities.py`, `factory.py`, `completion.py`, `partial_outcomes.py`.

Edit: `coding_tools.py`, `coding_tool_authority.py`, `tool_schemas.py`,
`ast_edits.py`, `ast_tools.py`, `hashline.py`, `patching.py`,
`patch_contracts.py`, `file_compat.py`, `repository_io.py`,
`git_safety.py`.

LSP: `lsp_adapter.py`, `lsp_capabilities.py`, `lsp_tools.py`.

Verify: `verifier_registry.py`, `verifier_discovery.py`,
`verifier_discovery_contracts.py`, `verifier_contracts.py`,
`verifier_planning.py`, `verifier_execution.py`, `verifier_operations.py`,
`verifier_parsing.py`, `verifier_artifacts.py`, `verifier_workspace.py`,
`verifier_activity_factory.py`, `verifier_postimages.py`.

Repair/review: `repair_*.py`, `review_*.py`, `reviewer_*.py`,
`escalation.py`, `escalation_contracts.py`, `turn_advisor.py`.

Workflow kernel: `workflow.py`, `workflow_kernel.py`,
`workflow_kernel_admin.py`, `workflow_kernel_types.py`,
`workflow_runner.py`, `workflow_planning.py`, `workflow_author.py`,
`workflow_provider.py`, `workflow_ids.py`, `workflow_lineage.py`,
`workflow_cancellation.py`, `workflow_retry.py`, `workflow_backup.py`,
`workflow_evidence.py`, `workflow_evidence_export.py`,
`workflow_final.py`, `workflow_orientation.py`, `workflow_verification.py`,
`workflow_patch_evidence.py`, `workflow_model_review.py`,
`workflow_repair*.py`, `workflow_review*.py`, `workflow_tool.py`,
`workflow_tool_rejections.py`, `workflow_contracts.py`,
`workflow_artifacts.py`.

Compat/CLI: `cli.py`, `__main__.py`, `compatibility.py`,
`browser_compat.py`, `instructions.py`, `contracts.py`, `errors.py`,
`typed_artifacts.py`, `artifact_tools.py`.

`tq_kernel/` = event store (sqlite, reducer, projections, backup, SSE).
`tq_runtime/` = coordinator, policy, providers, write gateway, artifacts.
`tq_eval/` = isolated evaluator (do not import from production).

## Isolated side work (not product)

`isolated_side_work/{context_memory_observatory,evaluation_regression_lab,incident_command_center,model_meter_dashboard,model_training_dashboard,operations_governance_console}` — Next/Vite labs, do not merge.
