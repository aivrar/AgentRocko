# Four-donor feature comparison

[Current scorecard](../../../../2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md) · [Itemized work](WORK-BLOCKS.md)

Family assignment is not individual route/control acceptance. This file records current source comparisons; exact current task status is in work-ledger.json. Earlier evidence remains linked and is not a new runtime test.

<a id="tq01"></a>

## TQ01 — Model pool, owned lifecycle, placement and concurrency

**State:** adapted. **Donor(s):** tq.

AR owns model instances, GPU UUID reservations, context/sequence capacity, load/unload and bounded admission. Shared request fields cover context and slots; do not report those as missing vLLM options. Exact loader exceptions are TQ02/TQ03.

**Closure:** Retain qualified lifecycle paths; changes to options require one exact argv/contract check and a representative installed load, not repeating all model qualifications.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:shared/fleet_controller.py](E:/linux/template/app/apps/TQ_Server/shared/fleet_controller.py)
- [tq:shared/fleet_http.py](E:/linux/template/app/apps/TQ_Server/shared/fleet_http.py)
- [tq:agent/sequence_slot_pool.py](E:/linux/template/app/apps/TQ_Server/agent/sequence_slot_pool.py)

AR source/evidence:

- [src/agent_rocko/inference_model_fleet.py](../../../../src/agent_rocko/inference_model_fleet.py)
- [src/agent_rocko/inference_model_contracts.py](../../../../src/agent_rocko/inference_model_contracts.py)
- [src/agent_rocko/global_resource_broker.py](../../../../src/agent_rocko/global_resource_broker.py)

**Current work items:** [B00-09](WORK-BLOCKS.md#b00-09), [B00-13](WORK-BLOCKS.md#b00-13), [B00-39](WORK-BLOCKS.md#b00-39), [B11-04](WORK-BLOCKS.md#b11-04), [B11-05](WORK-BLOCKS.md#b11-05).

**Historical records linked:** 3; original text remains in legacy-reconciliation.json.

<a id="tq02"></a>

## TQ02 — llama.cpp/Buun loader parameter parity

**State:** partial. **Donor(s):** tq.

Confirmed missing mmproj companion-artifact binding and --mmproj forwarding. Stock/Buun, split mode/main GPU/tensor split, K/V types, flash attention, ubatch, mmap/mlock, reasoning and VBR controls already exist. AR fixes --cache-ram and idle-slot-cache policy rather than exposing all donor cache switches; record that resource-policy difference explicitly. Rotor/Prism are excluded by user instruction.

**Closure:** Verified projector acquisition/binding, typed launch option, honest vision capability, manual/API controls; reconcile each remaining donor cache/fit option as supported, fixed policy, unsupported by selected runtime, or explicitly excluded. No arbitrary extra-args escape hatch.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:shared/fleet_controller.py](E:/linux/template/app/apps/TQ_Server/shared/fleet_controller.py)
- [tq:llama/services.py](E:/linux/template/app/apps/TQ_Server/llama/services.py)
- [tq:ui.html](E:/linux/template/app/apps/TQ_Server/ui.html)

AR source/evidence:

- [src/agent_rocko/inference_model_contracts.py](../../../../src/agent_rocko/inference_model_contracts.py)
- [src/agent_rocko/ui/model-workspaces.js](../../../../src/agent_rocko/ui/model-workspaces.js)

**Current work items:** [B00-06](WORK-BLOCKS.md#b00-06), [B02-01](WORK-BLOCKS.md#b02-01), [B02-04](WORK-BLOCKS.md#b02-04).

**Historical records linked:** 2; original text remains in legacy-reconciliation.json.

<a id="tq03"></a>

## TQ03 — vLLM multimodal load options

**State:** partial. **Donor(s):** tq.

AR VllmEngineOptions lacks donor mm_processor_kwargs and limit_mm_per_prompt. GPU utilization, dtype, quantization, KV type, parser, eager/prefix caching, reviewed trust_remote_code, context and capacity already have typed equivalents.

**Closure:** Expose reviewed bounded multimodal options with types/help, backend forwarding and capability-dependent visibility; preserve reserved resource limits.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:shared/fleet_controller.py](E:/linux/template/app/apps/TQ_Server/shared/fleet_controller.py)
- [tq:vllm_services/services.py](E:/linux/template/app/apps/TQ_Server/vllm_services/services.py)
- [tq:ui.html](E:/linux/template/app/apps/TQ_Server/ui.html)

AR source/evidence:

- [src/agent_rocko/inference_model_contracts.py](../../../../src/agent_rocko/inference_model_contracts.py)
- [src/agent_rocko/ui/model-workspaces.js](../../../../src/agent_rocko/ui/model-workspaces.js)

**Current work items:** [B00-07](WORK-BLOCKS.md#b00-07), [B02-02](WORK-BLOCKS.md#b02-02), [B02-04](WORK-BLOCKS.md#b02-04).

**Historical records linked:** 2; original text remains in legacy-reconciliation.json.

<a id="tq04"></a>

## TQ04 — LM Studio, hosted endpoints and CLI providers

**State:** partial. **Donor(s):** tq.

SDK load/unload has typed context, GPU ratio/main/split/disabled GPUs, KV, batch, experts and mmap options; inference uses the endpoint. CLI/native composition and finite recovery exist. Provider/version-dependent effectiveness and model role fitness are qualification facts, not missing donor code. Daily/startup CLI update policy must stay dynamic; do not pin an obsolete model list. Control follow-up: D26-C03: Both local snapshots target SDK 1.5.0. TQ injects three private wire keys by replacing the SDK load-config converter. AR exposes public SDK options, reports these three unsupported, and restricts observed LM routes to capacity 1. TTL including no idle expiry, GPU ratio/main/split/disabled GPUs, context, KV types, eval batch and experts already have bindings. Do not claim full donor load-option parity or copy the private monkey patch under the user's no-fragile-code rule.

**Closure:** Reuse existing mixed-provider evidence; test only changed transport/load behavior. Carry legacy latency/introspection/role-fit items under X07. See CONTROL-AND-PARAMETER-REVIEW.md for exact source references and closure requirements.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:remote_api/lmstudio.py](E:/linux/template/app/apps/TQ_Server/remote_api/lmstudio.py)
- [tq:remote_api/agent_runtimes.py](E:/linux/template/app/apps/TQ_Server/remote_api/agent_runtimes.py)
- [tq:remote_api/proxy.py](E:/linux/template/app/apps/TQ_Server/remote_api/proxy.py)

AR source/evidence:

- [src/agent_rocko/lm_studio.py](../../../../src/agent_rocko/lm_studio.py)
- [src/agent_rocko/lm_studio_lifecycle.py](../../../../src/agent_rocko/lm_studio_lifecycle.py)
- [src/agent_rocko/ui/lm-studio-workspace.js](../../../../src/agent_rocko/ui/lm-studio-workspace.js)

**Current work items:** [B00-08](WORK-BLOCKS.md#b00-08), [B02-03](WORK-BLOCKS.md#b02-03), [B03-09](WORK-BLOCKS.md#b03-09), [B11-04](WORK-BLOCKS.md#b11-04), [B11-05](WORK-BLOCKS.md#b11-05), [B11-08](WORK-BLOCKS.md#b11-08), [B11-09](WORK-BLOCKS.md#b11-09), [B11-10](WORK-BLOCKS.md#b11-10).

**Historical records linked:** 3; original text remains in legacy-reconciliation.json.

<a id="tq05"></a>

## TQ05 — Model search, HF token, Xet, install packs and component release

**State:** qualification. **Donor(s):** tq, tts, omni, vme.

Search, encrypted HF token, managed acquisition, progress/cancel/reuse, component verification and release are implemented. Package presence, installable weights, gated permission, load and useful inference remain separate states. Broad old non-installable ledgers are stale; do not reclassify installed libraries as absent.

**Closure:** Maintain current per-engine/component evidence matrix, exact remaining pack/weight blockers and gated-token qualification. No automatic download of every model; no neural RIFE/upscale downloads.

**Evidence level:** Historical installed package inventory and representative weighted smokes; latest final-readiness AudioLab install/load/generate/unload evidence

Donor/reference sources:

- [tq:shared/hub.py](E:/linux/template/app/apps/TQ_Server/shared/hub.py)
- [tts:server/tts_api_server.py](E:/tts_server/server/tts_api_server.py)
- [omni:server/routers/setup.py](E:/linux/template/app/apps/Omni_Studio/server/routers/setup.py)
- [vme:bridge_models.py](E:/video-maker-editor/bridge_models.py)

AR source/evidence:

- [src/agent_rocko/ui/components-client.js](../../../../src/agent_rocko/ui/components-client.js)
- [config/product/tts-engine-lock-status.json](../../../../config/product/tts-engine-lock-status.json)
- [config/product/omni-engines.json](../../../../config/product/omni-engines.json)

**Current work items:** [B00-05](WORK-BLOCKS.md#b00-05), [B00-15](WORK-BLOCKS.md#b00-15), [B00-24](WORK-BLOCKS.md#b00-24), [B00-27](WORK-BLOCKS.md#b00-27), [B00-40](WORK-BLOCKS.md#b00-40), [B02-05](WORK-BLOCKS.md#b02-05), [B09-01](WORK-BLOCKS.md#b09-01), [B09-02](WORK-BLOCKS.md#b09-02).

**Historical records linked:** 7; original text remains in legacy-reconciliation.json.

<a id="tq06"></a>

## TQ06 — Main/sub-orchestrators, workers, reviewers, plans and durable completion

**State:** partial. **Donor(s):** tq, vme.

AR composes dynamic owned child workflows, quotas/depth, dependency results, independent review and candidate-author/validation phases. Generic effect tools are deliberately not placed in every recursive worker. A copied donor profile does not mean that exact prompt/tool floor is selected (TQ09). Donor triad returns executor answers even after reviewer rejection; copying that weaker gate would regress AR. D26-C25: managed-operation plan revisions and explicit reviewer-task/advisory acceptance are not equivalent to existing bounded repair rounds; B03-08.

**Closure:** Retain independent review and explicit planning semantics; fix demonstrated harness failures directly, rather than making AR author harness repairs. Source-only mailbox fix is carried in X01.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:agent/agent_orchestrator.py](E:/linux/template/app/apps/TQ_Server/agent/agent_orchestrator.py)
- [tq:agent/managed_operations.py](E:/linux/template/app/apps/TQ_Server/agent/managed_operations.py)
- [tq:agent/fleet_team_control.py](E:/linux/template/app/apps/TQ_Server/agent/fleet_team_control.py)
- [vme:bridge_orchestrator.py](E:/video-maker-editor/bridge_orchestrator.py)

AR source/evidence:

- [src/agent_rocko/harness_routing.py](../../../../src/agent_rocko/harness_routing.py)
- [src/agent_rocko/orchestrator_application_services.py](../../../../src/agent_rocko/orchestrator_application_services.py)
- [src/agent_rocko/durable_agent_graph.py](../../../../src/agent_rocko/durable_agent_graph.py)
- [config/product/harness-library/recursive-phase-dispositions.json](../../../../config/product/harness-library/recursive-phase-dispositions.json)

**Current work items:** [B00-10](WORK-BLOCKS.md#b00-10), [B00-11](WORK-BLOCKS.md#b00-11), [B03-08](WORK-BLOCKS.md#b03-08), [B11-01](WORK-BLOCKS.md#b11-01), [B11-02](WORK-BLOCKS.md#b11-02), [B11-03](WORK-BLOCKS.md#b11-03), [B11-05](WORK-BLOCKS.md#b11-05), [B11-08](WORK-BLOCKS.md#b11-08), [B11-09](WORK-BLOCKS.md#b11-09), [B11-10](WORK-BLOCKS.md#b11-10).

**Historical records linked:** 84; original text remains in legacy-reconciliation.json.

<a id="tq07"></a>

## TQ07 — Bounded context, compaction, complete searchable archive

**State:** adapted. **Donor(s):** tq.

Permission-scoped durable history/search and bounded working context are composed; archived history is not the live prompt. Recent oversized-record quarantine fix is source-only. Full replay/re-hash on every turn remains a measured design issue in Grok perf F15 (X05), not evidence that archive search is absent.

**Closure:** Keep cursor/permission/compaction invariants. Improve replay cost through justified checkpoint projection only when implementing X05, with no loss of verification.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:agent/agent_compact.py](E:/linux/template/app/apps/TQ_Server/agent/agent_compact.py)
- [tq:agent/conversation_history.py](E:/linux/template/app/apps/TQ_Server/agent/conversation_history.py)
- [tq:agent/hindsight_memory.py](E:/linux/template/app/apps/TQ_Server/agent/hindsight_memory.py)

AR source/evidence:

- [src/agent_rocko/conversation_authority.py](../../../../src/agent_rocko/conversation_authority.py)
- [src/agent_rocko/execution_archive_sources.py](../../../../src/agent_rocko/execution_archive_sources.py)
- [src/agent_rocko/mediated_context_rollover.py](../../../../src/agent_rocko/mediated_context_rollover.py)

**Current work items:** [B00-10](WORK-BLOCKS.md#b00-10), [B09-05](WORK-BLOCKS.md#b09-05), [B11-04](WORK-BLOCKS.md#b11-04), [B11-06](WORK-BLOCKS.md#b11-06).

**Historical records linked:** 3; original text remains in legacy-reconciliation.json.

<a id="tq08"></a>

## TQ08 — Memory semantics

**State:** accepted_difference. **Donor(s):** tq.

Approved 2026-09-26: retain explicit capsule grants and bounded FTS. No implicit global all-agent namespace or embedding requirement. Remaining exact block-description/size/keeper-whitelist semantics are a compatibility decision, not permission to weaken AR scope or reopen the approved memory design.

**Closure:** Keep all five recorded memory decisions visible; exact legacy aliases do not block product readiness.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:agent/agent_memory.py](E:/linux/template/app/apps/TQ_Server/agent/agent_memory.py)
- [tq:agent/hindsight_memory.py](E:/linux/template/app/apps/TQ_Server/agent/hindsight_memory.py)

AR source/evidence:

- [src/agent_rocko/memory_maintenance.py](../../../../src/agent_rocko/memory_maintenance.py)
- [config/product/harness-library/full-behavior-semantic-dispositions.json](../../../../config/product/harness-library/full-behavior-semantic-dispositions.json)

**Current work items:** [B00-11](WORK-BLOCKS.md#b00-11), [B11-06](WORK-BLOCKS.md#b11-06).

**Historical records linked:** 13; original text remains in legacy-reconciliation.json.

<a id="tq09"></a>

## TQ09 — Profiles, maintained/curated skills and role selection

**State:** partial. **Donor(s):** tq.

All 116 retained instruction/metadata files match current donor normalized text: 59 profiles, 18 maintained skills, 33 curated skills, six metadata files. The 349-record ledger still has exact-role/procedure partials. Production selection is AR routing policy, not the preservation manifest or empty optional published-skill assignments. Each old partial is retained verbatim in the crosswalk.

**Closure:** For intended specialist behavior, map prompt/procedure, tool floor, phase, permission and reviewer. Mark replaced/deferred exact personas explicitly; do not bulk-enable donor prompts or treat read-only recursive roles as missing writes.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:agent/profiles](E:/linux/template/app/apps/TQ_Server/agent/profiles)
- [tq:agent/native_skills](E:/linux/template/app/apps/TQ_Server/agent/native_skills)
- [tq:agent/curated_skills](E:/linux/template/app/apps/TQ_Server/agent/curated_skills)
- [tq:agent/maintained_skill_router.py](E:/linux/template/app/apps/TQ_Server/agent/maintained_skill_router.py)

AR source/evidence:

- [config/product/harness-library/full-behavior-semantic-dispositions.json](../../../../config/product/harness-library/full-behavior-semantic-dispositions.json)
- [config/product/harness-library/recursive-phase-dispositions.json](../../../../config/product/harness-library/recursive-phase-dispositions.json)
- [src/agent_rocko/harness_routing.py](../../../../src/agent_rocko/harness_routing.py)

**Current work items:** [B00-10](WORK-BLOCKS.md#b00-10), [B00-11](WORK-BLOCKS.md#b00-11), [B03-01](WORK-BLOCKS.md#b03-01), [B11-04](WORK-BLOCKS.md#b11-04), [B11-07](WORK-BLOCKS.md#b11-07), [B11-08](WORK-BLOCKS.md#b11-08), [B11-11](WORK-BLOCKS.md#b11-11), [B12-01](WORK-BLOCKS.md#b12-01), [B12-03](WORK-BLOCKS.md#b12-03), [B12-04](WORK-BLOCKS.md#b12-04).

**Historical records linked:** 115; original text remains in legacy-reconciliation.json.

<a id="tq10"></a>

## TQ10 — General workspace coding, index, run/debug and candidate workflow

**State:** partial. **Donor(s):** tq.

AR has stateless repository manifest, bounded candidate edits/checks/review, workspaces, checkpoints and publication authorities. Donor persistent semantic index/richer summary and exact normal direct-write semantics are not equivalent. Workspace dev-server preview was explicitly rejected, and must not be reopened as an unapproved listener/process feature.

**Closure:** Reconcile useful index/describe and general-project run/debug experience through existing owned execution; preserve approved candidate boundaries. Record any remaining capability restriction distinctly from missing source.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:agent/workspace_index.py](E:/linux/template/app/apps/TQ_Server/agent/workspace_index.py)
- [tq:agent/workspace_control.py](E:/linux/template/app/apps/TQ_Server/agent/workspace_control.py)
- [tq:agent/workspace_promotions.py](E:/linux/template/app/apps/TQ_Server/agent/workspace_promotions.py)
- [tq:tq_coding](E:/linux/template/app/apps/TQ_Server/tq_coding)

AR source/evidence:

- [src/agent_rocko/self_build_workspace.py](../../../../src/agent_rocko/self_build_workspace.py)
- [src/agent_rocko/workspace_experiments.py](../../../../src/agent_rocko/workspace_experiments.py)
- [src/agent_rocko/mediated_self_build.py](../../../../src/agent_rocko/mediated_self_build.py)

**Current work items:** [B00-12](WORK-BLOCKS.md#b00-12), [B03-02](WORK-BLOCKS.md#b03-02), [B11-08](WORK-BLOCKS.md#b11-08).

**Historical records linked:** 34; original text remains in legacy-reconciliation.json.

<a id="tq11"></a>

## TQ11 — Browser automation, snapshots, tracing, uploads and codegen

**State:** adapted. **Donor(s):** tq, vme.

Production browser has locator actions, state/snapshots, downloads/uploads, network/trace/HAR and codegen families. Browser specialist intentionally retains only four observation actions; main tool/UI have a wider set. Recent trace-tree polling fix is source-only. Pixel/vision workflows remain TQ12.

**Closure:** Keep specialist action whitelist aligned with routing and existing browser ownership; no broad retest unless changed.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:tools/browser_tools.py](E:/linux/template/app/apps/TQ_Server/tools/browser_tools.py)
- [tq:agent/browser_launcher.py](E:/linux/template/app/apps/TQ_Server/agent/browser_launcher.py)
- [vme:agent-tools](E:/video-maker-editor/agent-tools)

AR source/evidence:

- [src/agent_rocko/browser_control.py](../../../../src/agent_rocko/browser_control.py)
- [src/agent_rocko/browser_capture.py](../../../../src/agent_rocko/browser_capture.py)
- [src/agent_rocko/browser_codegen.py](../../../../src/agent_rocko/browser_codegen.py)
- [src/agent_rocko/browser_download.py](../../../../src/agent_rocko/browser_download.py)

**Current work items:** Retained baseline; no new task automatically opened..

**Historical records linked:** 36; original text remains in legacy-reconciliation.json.

<a id="tq12"></a>

## TQ12 — Vision, OCR and pixel-grounded browser interaction

**State:** missing. **Donor(s):** tq.

Confirmed ledger gaps: browser_pixel_locate/click, locate_element_in_screenshot, describe_image, scrape_page_visual lack a typed production image-analysis/grounding service tied to a fresh screenshot and authorized action. Screenshot capture and locator clicks alone do not provide this.

**Closure:** Artifact-bound vision result with capability-qualified model, stale-screen rejection, bounded coordinates and explicit browser interaction authority; UI/manual and intended tool access.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:agent/agent_pixel_grounding.py](E:/linux/template/app/apps/TQ_Server/agent/agent_pixel_grounding.py)
- [tq:tools/browser_tools.py](E:/linux/template/app/apps/TQ_Server/tools/browser_tools.py)

AR source/evidence:

- [src/agent_rocko/browser_control.py](../../../../src/agent_rocko/browser_control.py)
- [config/product/harness-library/full-behavior-semantic-dispositions.json](../../../../config/product/harness-library/full-behavior-semantic-dispositions.json)

**Current work items:** [B03-03](WORK-BLOCKS.md#b03-03).

**Historical records linked:** 41; original text remains in legacy-reconciliation.json.

<a id="tq13"></a>

## TQ13 — Search providers and news research

**State:** partial. **Donor(s):** tq.

DDG HTTP search with domain/freshness is composed. One-call browser-rendered Google/Bing/Brave provider choice and multi-outlet news extraction are not. Existing approved browser navigation is an alternative primitive, not that complete donor workflow.

**Closure:** Adapt intended provider/research workflow with explicit reviewed targets, cancellation and bounded extraction; retain provider failure visibility.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:tools/web.py](E:/linux/template/app/apps/TQ_Server/tools/web.py)
- [tq:tools/web_search_engines.py](E:/linux/template/app/apps/TQ_Server/tools/web_search_engines.py)
- [tq:tools/web_workflow.py](E:/linux/template/app/apps/TQ_Server/tools/web_workflow.py)

AR source/evidence:

- [src/agent_rocko/mediated_web_requests.py](../../../../src/agent_rocko/mediated_web_requests.py)
- [config/product/harness-library/full-behavior-semantic-dispositions.json](../../../../config/product/harness-library/full-behavior-semantic-dispositions.json)

**Current work items:** [B03-04](WORK-BLOCKS.md#b03-04).

**Historical records linked:** 16; original text remains in legacy-reconciliation.json.

<a id="tq14"></a>

## TQ14 — Connector accounts, credentials and provider operations

**State:** partial. **Donor(s):** tq.

Connector adapter families are composed behind account/action authorities; provider writes remain authorized effects. Claude fixed token metadata, OAuth expiry and Outlook identity handling in source. Audit2 also fixes disconnect-then-expire CR2; current diff/source presence is reviewed, but the fix is not installed. Credentialless live providers cannot be declared qualified by source coverage.

**Closure:** Deliver source fixes with X02 and retain provider-specific credentials/qualification status; do not send mail/messages as an audit probe.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:agent/connectors](E:/linux/template/app/apps/TQ_Server/agent/connectors)

AR source/evidence:

- [src/agent_rocko/connectors](../../../../src/agent_rocko/connectors)
- [src/agent_rocko/connector_application_services.py](../../../../src/agent_rocko/connector_application_services.py)

**Current work items:** [B00-08](WORK-BLOCKS.md#b00-08), [B00-13](WORK-BLOCKS.md#b00-13), [B10-01](WORK-BLOCKS.md#b10-01).

**Historical records linked:** 65; original text remains in legacy-reconciliation.json.

<a id="tq15"></a>

## TQ15 — Canvas and arbitrary artifact/local-URL handoff

**State:** partial. **Donor(s):** tq.

AR has an optional side canvas/artifact workspace. Donor canvas_open_artifact arbitrary path-to-verified-attachment and canvas_open_local_url owned-loopback proof are not one-call mediated projections. Accepted rejection of workspace_preview does not imply rejecting every safe canvas attachment.

**Closure:** Finish intended owned-artifact handoff; classify local URL case against ownership policy. Do not introduce unowned dev servers.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:tools/canvas_tools.py](E:/linux/template/app/apps/TQ_Server/tools/canvas_tools.py)

AR source/evidence:

- [src/agent_rocko/ui](../../../../src/agent_rocko/ui)
- [config/product/harness-library/full-behavior-semantic-dispositions.json](../../../../config/product/harness-library/full-behavior-semantic-dispositions.json)

**Current work items:** [B00-10](WORK-BLOCKS.md#b00-10), [B03-05](WORK-BLOCKS.md#b03-05).

**Historical records linked:** 4; original text remains in legacy-reconciliation.json.

<a id="tq16"></a>

## TQ16 — Cross-creator recipes, setup and brief-to-finished-video orchestration

**State:** partial. **Donor(s):** tq, tts, omni, vme.

Primitive generation, project compilation and render routes exist. vme.project production_create explicitly performs no provider calls or model loads. Exact donor media_mesh recipe/plan/setup and resumable narration-to-project-to-render-to-cleanup procedure are not fully published immutable AR skills. Do not confuse project compilation with executing all generation stages. Control follow-up: D26-C06: AR can generate Speech separately and place saved audio/caption/timing artifact IDs in the editor. It does not expose the donor workflow selecting text clips/track/all, generating their speech, replacing source text/captions by scope, and tracking resumable per-item results/retry/cancel. The project production compiler explicitly makes no provider calls. Manual artifact placement and preserved sidecars do not complete this workflow.

**Closure:** Bind an existing-authority workflow with durable task results, model resource release, review and final output. Reuse current component installer and media primitives, not donor shell installers. See CONTROL-AND-PARAMETER-REVIEW.md for exact source references and closure requirements.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:tools/creator_media_tools.py](E:/linux/template/app/apps/TQ_Server/tools/creator_media_tools.py)
- [vme:bridge_ai_production.py](E:/video-maker-editor/bridge_ai_production.py)

AR source/evidence:

- [src/agent_rocko/vme_production.py](../../../../src/agent_rocko/vme_production.py)
- [src/agent_rocko/vme_application_services.py](../../../../src/agent_rocko/vme_application_services.py)
- [src/agent_rocko/harness_routing.py](../../../../src/agent_rocko/harness_routing.py)

**Current work items:** [B00-35](WORK-BLOCKS.md#b00-35), [B00-38](WORK-BLOCKS.md#b00-38), [B03-06](WORK-BLOCKS.md#b03-06), [B07-06](WORK-BLOCKS.md#b07-06).

**Historical records linked:** 10; original text remains in legacy-reconciliation.json.

<a id="tq17"></a>

## TQ17 — Alternative orchestration, learned procedures, PRM and LoRA research

**State:** deferred. **Donor(s):** tq.

Donor has triad/committee/debate/ToT/blackboard/dual-system runners, heuristic/learned numpy PRM, curriculum skill records and externally trained LoRA registry. They are not all AR production-selected equivalents. This is retained research under PORT19-33, not a mandate to add every framework, serial runner, unqualified dashboard or weak acceptance rule before donor app workflows work.

**Closure:** Explicitly select a useful, measured adaptation before adding code; do not count dormant research scaffolding as a working baseline or an automatic release blocker.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:agent/agent_triad.py](E:/linux/template/app/apps/TQ_Server/agent/agent_triad.py)
- [tq:agent/agent_prm.py](E:/linux/template/app/apps/TQ_Server/agent/agent_prm.py)
- [tq:agent/agent_prm_trainer.py](E:/linux/template/app/apps/TQ_Server/agent/agent_prm_trainer.py)
- [tq:agent/agent_lora_pipeline.py](E:/linux/template/app/apps/TQ_Server/agent/agent_lora_pipeline.py)
- [tq:agent/agent_skill_forge.py](E:/linux/template/app/apps/TQ_Server/agent/agent_skill_forge.py)
- [tq:tq_eval](E:/linux/template/app/apps/TQ_Server/tq_eval)
- [tq:tq_kernel](E:/linux/template/app/apps/TQ_Server/tq_kernel)
- [tq:isolated_side_work](E:/linux/template/app/apps/TQ_Server/isolated_side_work)

AR source/evidence:

- [HARNESS-MASTER-OVERVIEW.md](../../../../HARNESS-MASTER-OVERVIEW.md)
- [config/product/harness-library/full-behavior-semantic-dispositions.json](../../../../config/product/harness-library/full-behavior-semantic-dispositions.json)

**Current work items:** [B00-11](WORK-BLOCKS.md#b00-11), [B00-14](WORK-BLOCKS.md#b00-14), [B11-07](WORK-BLOCKS.md#b11-07), [B11-11](WORK-BLOCKS.md#b11-11), [B12-02](WORK-BLOCKS.md#b12-02), [B12-03](WORK-BLOCKS.md#b12-03), [B12-04](WORK-BLOCKS.md#b12-04), [B12-05](WORK-BLOCKS.md#b12-05).

**Historical records linked:** 2; original text remains in legacy-reconciliation.json.

<a id="tq18"></a>

## TQ18 — Host diagnostics, arbitrary acquisition and deferred connectors

**State:** decision. **Donor(s):** tq.

Broad arbitrary-directory/port/process/cache snapshots and arbitrary URL download are narrower in AR. Five old missing records (MediaBuddy/find-real-media/login/register) remain explicitly deferred. Auto-profile classification and one-call arbitrary model comparison differ from AR routing and evidence-qualified models; do not silently call them ported.

**Closure:** Decide intended bounded manual/tool equivalents against AR ownership policy; no credentials or host-wide mutable access added merely to close an old ledger label.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tq:tools](E:/linux/template/app/apps/TQ_Server/tools)

AR source/evidence:

- [config/product/harness-library/full-behavior-semantic-dispositions.json](../../../../config/product/harness-library/full-behavior-semantic-dispositions.json)
- [src/agent_rocko/mediated_application_services.py](../../../../src/agent_rocko/mediated_application_services.py)

**Current work items:** [B00-05](WORK-BLOCKS.md#b00-05), [B00-09](WORK-BLOCKS.md#b00-09), [B00-12](WORK-BLOCKS.md#b00-12), [B00-13](WORK-BLOCKS.md#b00-13), [B02-05](WORK-BLOCKS.md#b02-05), [B03-07](WORK-BLOCKS.md#b03-07).

**Historical records linked:** 80; original text remains in legacy-reconciliation.json.

<a id="tts01"></a>

## TTS01 — Full TTS server, engine catalog and lifecycle

**State:** partial. **Donor(s):** tts.

Audit target is the full tts_server distro, not tts_module. All 20 descriptors (19 speech engines plus Whisper), private gateway, workers, lifecycle and model-specific schemas are retained. Library dependencies and eight retained weighted workflow qualifications do not prove every model/variant usable. Control follow-up: D26-C01: Donor spawn takes auto/fp16/bf16/fp32 and has exact-worker stop, unload, restart and logs. AR's public load/scale/unload action allows model, device, count and wait settings, but no precision or worker identity. The precision selector later in creative-workspaces.js belongs to Omni, not Speech. Model-wide unload is not exact-worker control. Later exact review: D26-C10: Donor /api/whisper lists loaded sizes and supports size-only load/unload inside workers. AR exposes model=whisper lifecycle and per-transcription whisper_size, without equivalent size-only lifecycle/status. D26-C16: the full TTS donor Setup Install All convenience has no manual selected-batch equivalent; component-specific installs exist. This is tracked for disposition, not automatic bulk download.

**Closure:** Keep per-engine install/load/inference/output/cleanup status and exact external blocker. Reuse Edge, SpeechT5, Kokoro, F5, Whisper, Chatterbox, Parler, VoxCPM2 evidence; remaining weighted variants stay unqualified until needed. See CONTROL-AND-PARAMETER-REVIEW.md for exact source references and closure requirements. See CONTROL-REVIEW-2.md for the narrowed remaining work.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tts:server/tts_api_server.py](E:/tts_server/server/tts_api_server.py)
- [tts:server/tts_worker.py](E:/tts_server/server/tts_worker.py)
- [tts:server/config.py](E:/tts_server/server/config.py)

AR source/evidence:

- [engines/tts_server/server](../../../../engines/tts_server/server)
- [src/agent_rocko/tts_application_services.py](../../../../src/agent_rocko/tts_application_services.py)
- [src/agent_rocko/runtime_supervisor.py](../../../../src/agent_rocko/runtime_supervisor.py)
- [config/product/tts-engine-lock-status.json](../../../../config/product/tts-engine-lock-status.json)

**Current work items:** [B00-26](WORK-BLOCKS.md#b00-26), [B00-27](WORK-BLOCKS.md#b00-27), [B00-28](WORK-BLOCKS.md#b00-28), [B04-01](WORK-BLOCKS.md#b04-01), [B04-02](WORK-BLOCKS.md#b04-02), [B04-03](WORK-BLOCKS.md#b04-03), [B09-01](WORK-BLOCKS.md#b09-01).

**Historical records linked:** 26; original text remains in legacy-reconciliation.json.

<a id="tts02"></a>

## TTS02 — Speech parameters, references, chunk jobs, verification and subtitles

**State:** repair. **Donor(s):** tts.

48 donor PipelineTTSRequest fields are accounted for: same-name public parameters or explicit CAS reference/managed-output/worker selection adaptations; private AR DTO has all donor fields. Jobs/chunk edit/rerun/recover, output/manifest/verification, SRT generation and archives are composed. Same-name schema accounting is not proof that every range/default or live model honors a field. Control follow-up: D26-C02: AR pure preflight accepts speed=0, temperature=6, inter_pause_sec=61, min_silence_ms=60001 and clipping=0; donor and retained private DTO bounds reject them. Additional declaration deltas cover repetition_penalty, front_pad_sec, padding_sec, trim_db, front_protect_ms, end_protect_ms and lufs. The UI reads those public bounds, so early validation and help are incomplete. All 19 donor model-native default dictionaries match AR; this is not a wholesale missing-default issue. D26-C15: the VoxCPM2 style helper inserts at the cursor instead of replacing/prepending the leading voice design, unlike the donor.

**Closure:** Finish exact UI control/default/range matrix X06; only changed or newly qualified engines need representative audio checks. See CONTROL-AND-PARAMETER-REVIEW.md for exact source references and closure requirements.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tts:server/tts_api_server.py](E:/tts_server/server/tts_api_server.py)
- [tts:server/job_manager.py](E:/tts_server/server/job_manager.py)

AR source/evidence:

- [src/agent_rocko/tts_static_planning.py](../../../../src/agent_rocko/tts_static_planning.py)
- [src/agent_rocko/tts_application_services.py](../../../../src/agent_rocko/tts_application_services.py)
- [src/agent_rocko/ui/creative-workspaces.js](../../../../src/agent_rocko/ui/creative-workspaces.js)

**Current work items:** [B00-30](WORK-BLOCKS.md#b00-30), [B00-37](WORK-BLOCKS.md#b00-37), [B04-04](WORK-BLOCKS.md#b04-04).

**Historical records linked:** 22; original text remains in legacy-reconciliation.json.

<a id="tts03"></a>

## TTS03 — Voice library, projects, transcription and audio editing

**State:** partial. **Donor(s):** tts.

Voice import/readback/rename/delete/transcribe and project/job archive import are available. Donor audio effects/peaks/render are adapted to shared CAS-based media.audio and Finish, rather than missing because they are not tts.manage actions. Later exact review: D26-C12: AR has single-artifact import, inspect, rename, delete, transcription and audio import into Media. It has no donor select-all/multi-upload/multi-delete workflow or direct Play/Stop on a voice card. Metadata is available as JSON/Inspect; do not falsely call the data absent. Donor shows transcripts but has no inline transcript-edit control in this tab. D26-C14: All 27 fields of the 15 donor effect-menu entries have matching defaults and AR numeric builder controls, with equal or broader typed ranges. Five selection operations and padding also exist. Once queued, AR renders parameters as JSON with move/remove controls; donor edits sliders and toggles enabled state directly on each card. Broader numeric ranges are not missing fields or automatically defects.

**Closure:** Preserve shared editor reuse, bounded input/output and managed artifact ownership. Carry recent audio-assembler source fix in X01. See CONTROL-REVIEW-2.md for the narrowed remaining work.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tts:server/tts_api_server.py](E:/tts_server/server/tts_api_server.py)
- [tts:server/audio_editor.py](E:/tts_server/server/audio_editor.py)

AR source/evidence:

- [src/agent_rocko/tts_application_services.py](../../../../src/agent_rocko/tts_application_services.py)
- [src/agent_rocko/media_audio_application_services.py](../../../../src/agent_rocko/media_audio_application_services.py)
- [src/agent_rocko/ui/finish-workspace.js](../../../../src/agent_rocko/ui/finish-workspace.js)

**Current work items:** [B00-29](WORK-BLOCKS.md#b00-29), [B00-31](WORK-BLOCKS.md#b00-31), [B04-05](WORK-BLOCKS.md#b04-05), [B08-04](WORK-BLOCKS.md#b08-04), [B08-06](WORK-BLOCKS.md#b08-06).

**Historical records linked:** 22; original text remains in legacy-reconciliation.json.

<a id="tts04"></a>

## TTS04 — Gateway maintenance and moved-job reference recovery

**State:** decision. **Donor(s):** tts.

Donor has gc-jobs, clear-cache, kill/restart-stale-workers and temp cleanup endpoints. AR exposes narrower owned lifecycle/retention, not all raw administrative commands. Audit2 adds automatic six-hour temp-job sweeps; X08 records new lifecycle and durable-recovery concerns before shipping that change. Current donor _read_job rebases job/reference paths; AR retains the older body. Stable AR Linux managed paths may remove that need, so byte drift alone is not a confirmed portability bug. Later exact review: D26-C11: logs.read returns bounded sanitized durable operation records. Donor gateway/setup tails and live engine output are different data. Conditional legacy loopback proxy is not evidence that production manual/tool logging exposes these streams. C013: automatic retention now preserves committed and unreadable jobs until the existing confirmed deletion action. Worker stdout uses bounded rotation. These repairs are source-tested and await B10 delivery.

**Closure:** Reconcile each administrative action with owned cleanup; examine imported/restored TTS jobs before deciding whether reference rebasing is required. Never broad-delete live or referenced jobs. See CONTROL-REVIEW-2.md for the narrowed remaining work.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [tts:server/job_manager.py](E:/tts_server/server/job_manager.py)
- [tts:server/tts_api_server.py](E:/tts_server/server/tts_api_server.py)

AR source/evidence:

- [engines/tts_server/server/job_manager.py](../../../../engines/tts_server/server/job_manager.py)
- [src/agent_rocko/tts_application_services.py](../../../../src/agent_rocko/tts_application_services.py)
- [src/agent_rocko/runtime_supervisor.py](../../../../src/agent_rocko/runtime_supervisor.py)

**Current work items:** [B00-32](WORK-BLOCKS.md#b00-32), [B01-02](WORK-BLOCKS.md#b01-02), [B01-04](WORK-BLOCKS.md#b01-04), [B04-02](WORK-BLOCKS.md#b04-02), [B04-06](WORK-BLOCKS.md#b04-06).

**Historical records linked:** 23; original text remains in legacy-reconciliation.json.

<a id="om01"></a>

## OM01 — Omni engine catalog, load options and capability truth

**State:** qualification. **Donor(s):** omni.

Twelve identities, MiniMax specialized route and eleven generic managers; 34 generic modes plus ranked compositions. Owned load/unload/LoRA/placement controls adapt donor device/autospawn. Donor AnyGPT non-text, MiniCPM video and Moshi full duplex are not proven implemented baseline features; unsupported modes must remain visibly unsupported.

**Closure:** Update exact per-model library/weights/capability qualifications; do not invent missing donor implementations or load every multi-GB model for this source audit.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [omni:server/omni_worker.py](E:/linux/template/app/apps/Omni_Studio/server/omni_worker.py)
- [omni:server/routers/workers.py](E:/linux/template/app/apps/Omni_Studio/server/routers/workers.py)
- [omni:server/routers/setup.py](E:/linux/template/app/apps/Omni_Studio/server/routers/setup.py)

AR source/evidence:

- [config/product/omni-engines.json](../../../../config/product/omni-engines.json)
- [src/agent_rocko/omni_private_worker.py](../../../../src/agent_rocko/omni_private_worker.py)
- [src/agent_rocko/omni_application_services.py](../../../../src/agent_rocko/omni_application_services.py)

**Current work items:** [B00-15](WORK-BLOCKS.md#b00-15), [B00-24](WORK-BLOCKS.md#b00-24), [B05-04](WORK-BLOCKS.md#b05-04), [B09-01](WORK-BLOCKS.md#b09-01).

**Historical records linked:** 44; original text remains in legacy-reconciliation.json.

<a id="om02"></a>

## OM02 — ACE-Step advanced generation parameters

**State:** partial. **Donor(s):** omni.

Confirmed public-boundary gap: _GenRequest has 48 fields, while AR base generation forwards 15. Missing useful families include inference method, ADG/DCW, CoT/thinking/LM sampling, language, normalization/fades, audio codes/timesteps/batch and reference/cover controls. Many already execute inside AR private ACE worker. Raw URLs/output_name/autospawn are deliberate boundary adaptations, not requests to expose paths. Inherited modes share the omission. Control follow-up: D26-C07: The detailed field record distinguishes conservative text limits from wider semantic ranges. AR permits VAE shape length 1..8 while the donor DTO requires 3 and the retained decoder requires a rank-3 tensor with matching declared shape. ACE differences include LM temperature 5 vs 2, create-sample top-k 10000 vs 200, complete track count 64 vs 12, track name length 128 vs 32, vocal-language length 64 vs 16, and understand audio-codes 400000 vs 262144. Required nonempty strings are checked in AR code even where minLength is absent from its public schema. These are exact comparisons, not evidence that every wider numeric value crashes an engine. D26-C20: the donor Simple Mode LM-sample-to-generation composition is missing despite separate primitives.

**Closure:** Use parameter-comparison.json to account for every field. Forward effective parameters through bounded schemas and manual controls; omit or explain donor no-ops/unsupported engine versions. Support artifact-based reference inputs; check inherited modes and cancellation/resource limits. See CONTROL-AND-PARAMETER-REVIEW.md for exact source references and closure requirements.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [omni:server/routers/ace_step.py](E:/linux/template/app/apps/Omni_Studio/server/routers/ace_step.py)
- [omni:server/ace_step_loaders.py](E:/linux/template/app/apps/Omni_Studio/server/ace_step_loaders.py)

AR source/evidence:

- [src/agent_rocko/omni_generic_generation.py](../../../../src/agent_rocko/omni_generic_generation.py)
- [engines/omni/server/ace_step_loaders.py](../../../../engines/omni/server/ace_step_loaders.py)
- [src/agent_rocko/ui/creative-workspaces.js](../../../../src/agent_rocko/ui/creative-workspaces.js)

**Current work items:** [B00-21](WORK-BLOCKS.md#b00-21), [B05-01](WORK-BLOCKS.md#b05-01), [B05-02](WORK-BLOCKS.md#b05-02), [B05-03](WORK-BLOCKS.md#b05-03), [B05-04](WORK-BLOCKS.md#b05-04).

**Historical records linked:** 3; original text remains in legacy-reconciliation.json.

<a id="om03"></a>

## OM03 — AudioLab, MiniMax, MOSS and multimodal generation

**State:** partial. **Donor(s):** omni.

AudioLab generation/a2a/inpaint/unconditional/scoring/VAE primitives and ranking are source-bound. Core generation field comparison finds no missing named generation knob; CLAP variant uses worker load/ranked scorer selection, raw latent input becomes CAS artifact. MiniMax and MOSS use their own bounded paths. This is not blanket weighted-quality approval. Control follow-up: D26-C07: The detailed field record distinguishes conservative text limits from wider semantic ranges. AR permits VAE shape length 1..8 while the donor DTO requires 3 and the retained decoder requires a rank-3 tensor with matching declared shape. ACE differences include LM temperature 5 vs 2, create-sample top-k 10000 vs 200, complete track count 64 vs 12, track name length 128 vs 32, vocal-language length 64 vs 16, and understand audio-codes 400000 vs 262144. Required nonempty strings are checked in AR code even where minLength is absent from its public schema. These are exact comparisons, not evidence that every wider numeric value crashes an engine. Later exact review: D26-C13: TTS effective controls: language (donor UI English; worker empty means auto), seed (UI 1234; worker absent/-1 random), max_new_frames 2048 bounded 1..7500, temperature 1.7 (UI .1..3). SFX: seconds 10 (.1..30), steps 100 (1..200), cfg_scale 4 (0..20), sigma_shift 5 (0..20), seed 0, optional negative_prompt. AR passes model_params JSON; it has no typed inner-field schema or guided controls. Worker clamps frames/duration/steps, but CFG/sigma/temperature are simply converted, bypassing donor public-route bounds. D26-C17/C19: generic result commit recovery lacks retained private output; MOSS speech speed is accepted but ignored by the direct worker path.

**Closure:** Retain representative final-readiness AudioLab proof. Qualify additional retained workflows by capability, not every model permutation. Investigate unmatched field aliases before declaring defects. See CONTROL-AND-PARAMETER-REVIEW.md for exact source references and closure requirements. See CONTROL-REVIEW-2.md for the narrowed remaining work.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [omni:server/routers/audio_lab.py](E:/linux/template/app/apps/Omni_Studio/server/routers/audio_lab.py)
- [omni:server/routers/minimax_music3.py](E:/linux/template/app/apps/Omni_Studio/server/routers/minimax_music3.py)
- [omni:server/routers/moss.py](E:/linux/template/app/apps/Omni_Studio/server/routers/moss.py)
- [omni:server/routers/audio.py](E:/linux/template/app/apps/Omni_Studio/server/routers/audio.py)

AR source/evidence:

- [src/agent_rocko/omni_generic_generation.py](../../../../src/agent_rocko/omni_generic_generation.py)
- [src/agent_rocko/omni_application_services.py](../../../../src/agent_rocko/omni_application_services.py)
- [src/agent_rocko/ui/creative-workspaces.js](../../../../src/agent_rocko/ui/creative-workspaces.js)

**Current work items:** [B00-20](WORK-BLOCKS.md#b00-20), [B00-22](WORK-BLOCKS.md#b00-22), [B00-23](WORK-BLOCKS.md#b00-23), [B05-03](WORK-BLOCKS.md#b05-03), [B05-04](WORK-BLOCKS.md#b05-04), [B05-05](WORK-BLOCKS.md#b05-05), [B09-01](WORK-BLOCKS.md#b09-01), [B01-07](WORK-BLOCKS.md#b01-07), [B05-06](WORK-BLOCKS.md#b05-06).

**Historical records linked:** 8; original text remains in legacy-reconciliation.json.

<a id="om04"></a>

## OM04 — Comfy ownership, queue, history, cancellation and memory release

**State:** adapted. **Donor(s):** omni.

Instance discovery/start/stop, owned queue/history/wait, explicit batch cancellation, pending clearing, upstream history cleanup and idle-instance model freeing exist. Donor wildcard interrupt/clear is replaced by exact AR ownership and retained durable records. Old ledger text claiming no queue/wait source is stale.

**Closure:** Only remaining installed acceptance for changed controls needs checking; reuse prior exact-output and cleanup evidence.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [omni:server/routers/comfy.py](E:/linux/template/app/apps/Omni_Studio/server/routers/comfy.py)
- [omni:server/routers/jobs_routes.py](E:/linux/template/app/apps/Omni_Studio/server/routers/jobs_routes.py)

AR source/evidence:

- [src/agent_rocko/comfy_application_services.py](../../../../src/agent_rocko/comfy_application_services.py)
- [src/agent_rocko/comfy_private_supervisor.py](../../../../src/agent_rocko/comfy_private_supervisor.py)
- [src/agent_rocko/comfy_workflow_runtime.py](../../../../src/agent_rocko/comfy_workflow_runtime.py)

**Current work items:** [B00-19](WORK-BLOCKS.md#b00-19).

**Historical records linked:** 21; original text remains in legacy-reconciliation.json.

<a id="om05"></a>

## OM05 — Comfy extension and asset management

**State:** partial. **Donor(s):** omni.

AR node/model search and reviewed component/model bindings exist. Missing full per-custom-node install/update/enable/disable/reinstall/fix/uninstall, Manager catalog install and blueprint/template requirements-to-install workflow. A fixed qualified custom-node payload is not equivalent to managing additional extensions.

**Closure:** Adapt reviewed extension identities/dependencies, progress/cancel, ownership, rollback and restart through component authority; add safe model/asset acquisition rather than arbitrary donor shell or URL installs.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [omni:server/routers/extensions.py](E:/linux/template/app/apps/Omni_Studio/server/routers/extensions.py)
- [omni:server/routers/assets.py](E:/linux/template/app/apps/Omni_Studio/server/routers/assets.py)
- [omni:server/routers/registry.py](E:/linux/template/app/apps/Omni_Studio/server/routers/registry.py)

AR source/evidence:

- [src/agent_rocko/comfy_application_services.py](../../../../src/agent_rocko/comfy_application_services.py)
- [src/agent_rocko/comfy_model_bindings.py](../../../../src/agent_rocko/comfy_model_bindings.py)
- [src/agent_rocko/ui/creative-workspaces.js](../../../../src/agent_rocko/ui/creative-workspaces.js)

**Current work items:** [B00-18](WORK-BLOCKS.md#b00-18), [B06-03](WORK-BLOCKS.md#b06-03), [B06-04](WORK-BLOCKS.md#b06-04).

**Historical records linked:** 23; original text remains in legacy-reconciliation.json.

<a id="om06"></a>

## OM06 — Comfy startup memory, precision and performance controls

**State:** partial. **Donor(s):** omni.

Donor has 32 structured advanced startup options. AR exposes instance/port/GPU reservations, cpu_memory, vram_mode, one precision choice, preview_method and disable_pinned_memory. Missing useful cache/reserve/offload/mmap, separate UNet/VAE/text precision, attention/backend and execution tuning. Some donor network/manager/multi-user flags should remain fixed product policy rather than copied blindly.

**Closure:** For all 32 donor options record an effective AR option, compatible fixed policy or justified exclusion; expose retained user controls with defaults/ranges/help and argv checks.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [omni:server/comfy_startup.py](E:/linux/template/app/apps/Omni_Studio/server/comfy_startup.py)
- [omni:server/routers/comfy.py](E:/linux/template/app/apps/Omni_Studio/server/routers/comfy.py)

AR source/evidence:

- [src/agent_rocko/comfy_private_supervisor.py](../../../../src/agent_rocko/comfy_private_supervisor.py)
- [src/agent_rocko/ui/creative-workspaces.js](../../../../src/agent_rocko/ui/creative-workspaces.js)

**Current work items:** [B00-19](WORK-BLOCKS.md#b00-19), [B06-01](WORK-BLOCKS.md#b06-01), [B06-02](WORK-BLOCKS.md#b06-02).

**Historical records linked:** 9; original text remains in legacy-reconciliation.json.

<a id="om07"></a>

## OM07 — Comfy workflow library, requirements, staged input and live preview

**State:** partial. **Donor(s):** omni.

Saved/searchable/materialized workflows, typed parameters, analysis/compile/submit and final output import exist. PNG LoadImage staging is composed through submit(input_artifacts); manual UI binding, mask-specific semantics and live sampling previews remain. Earlier blanket staging-gap wording is superseded. Legacy output-directory inspection must be adapted to artifacts, not reintroduced as arbitrary path access. Later exact review: D26-C09: The production submit action accepts input_artifacts; LoadImage/image must reference the exact PNG CAS ID. Runtime validates/pins immutable inputs and stages them through the composed supervisor with operation ownership and cleanup. Client supports inputArtifacts, but current workspace submission does not pass it. Mask-specific staging remains absent. Earlier blanket missing-staged-input language was too broad. D26-C18: saved/per-run component placement policy and exact graph host/offload fit analysis are not composed; instance GPU reservations and shipped route/staged nodes do not implement this flow.

**Closure:** Reuse composed PNG staging, add manual binding/mask support and owned progress/preview events where supported; reconcile workflow node/model requirements with OM05 installation and preserve final-output import. See CONTROL-REVIEW-2.md for the narrowed remaining work.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [omni:server/routers/workflows.py](E:/linux/template/app/apps/Omni_Studio/server/routers/workflows.py)
- [omni:server/routers/previews.py](E:/linux/template/app/apps/Omni_Studio/server/routers/previews.py)
- [omni:server/routers/comfy.py](E:/linux/template/app/apps/Omni_Studio/server/routers/comfy.py)

AR source/evidence:

- [src/agent_rocko/comfy_workflow_catalog.py](../../../../src/agent_rocko/comfy_workflow_catalog.py)
- [src/agent_rocko/comfy_symbolic_compiler.py](../../../../src/agent_rocko/comfy_symbolic_compiler.py)
- [src/agent_rocko/comfy_application_services.py](../../../../src/agent_rocko/comfy_application_services.py)

**Current work items:** [B00-18](WORK-BLOCKS.md#b00-18), [B06-04](WORK-BLOCKS.md#b06-04), [B06-05](WORK-BLOCKS.md#b06-05), [B06-06](WORK-BLOCKS.md#b06-06), [B06-07](WORK-BLOCKS.md#b06-07).

**Historical records linked:** 23; original text remains in legacy-reconciliation.json.

<a id="om08"></a>

## OM08 — Media library, organization, ZIP export and safe retention

**State:** partial. **Donor(s):** omni, tts, vme.

Tags/collections/notes/pins, archive export and preview-first retention are adapted. User-approved policy keeps generated outputs referenced by runs/projects/canvas/pins/lineage. Audit2 A1 removes newly completed MiniMax private duplicates only after durable artifact completion (source-only); A3 still identifies duplicate Comfy outputs. Those cannot simply be deleted because cached identical prompts reuse filenames. Native Media request latency remains X03; VME caches are VM06. D26-C22: the donor long-form multi-segment audio composer is missing; existing shared single-input audio edits/finish do not provide it.

**Closure:** Retain reference safety and accepted native Export/Storage checks. For A3 first establish per-operation output identity and cache-safe ownership, then bounded cleanup; retain copies until that is proven. Do not delete source files referenced by future cache results.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [omni:server/routers/outputs.py](E:/linux/template/app/apps/Omni_Studio/server/routers/outputs.py)

AR source/evidence:

- [src/agent_rocko/artifact_archive.py](../../../../src/agent_rocko/artifact_archive.py)
- [src/agent_rocko/ui](../../../../src/agent_rocko/ui)
- [2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md](../../../../2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md)

**Current work items:** [B00-17](WORK-BLOCKS.md#b00-17), [B00-41](WORK-BLOCKS.md#b00-41), [B01-05](WORK-BLOCKS.md#b01-05), [B08-03](WORK-BLOCKS.md#b08-03), [B08-06](WORK-BLOCKS.md#b08-06).

**Historical records linked:** 6; original text remains in legacy-reconciliation.json.

<a id="om09"></a>

## OM09 — Donor server facade, keys, monitoring and chat sessions

**State:** partial. **Donor(s):** omni.

Standalone Omni HTTP tokens/ports/session authority/restart wrappers are replaced by AR ingress, grants, durable conversations, resource/logging and shutdown authorities. Models Playground and agentic chat are different paths. Exact donor URL compatibility is not an independently required public product. Direct Omni tools/tool_choice/response_format wrappers and standalone LoRA-at-spawn are not public bindings; shared assistant authorities alone do not qualify all Omni models for those roles.

**Closure:** Keep equivalent user lifecycle/diagnostics visible; source-only log rotation fixes and native shutdown/read errors are tracked separately.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [omni:server/routers/keys.py](E:/linux/template/app/apps/Omni_Studio/server/routers/keys.py)
- [omni:server/routers/maintenance_routes.py](E:/linux/template/app/apps/Omni_Studio/server/routers/maintenance_routes.py)
- [omni:server/routers/chat_sessions_routes.py](E:/linux/template/app/apps/Omni_Studio/server/routers/chat_sessions_routes.py)
- [omni:server/routers/sessions.py](E:/linux/template/app/apps/Omni_Studio/server/routers/sessions.py)

AR source/evidence:

- [src/agent_rocko/omni_application_services.py](../../../../src/agent_rocko/omni_application_services.py)
- [src/agent_rocko/conversation_authority.py](../../../../src/agent_rocko/conversation_authority.py)
- [src/agent_rocko/runtime_supervisor.py](../../../../src/agent_rocko/runtime_supervisor.py)

**Current work items:** [B00-16](WORK-BLOCKS.md#b00-16), [B00-24](WORK-BLOCKS.md#b00-24), [B00-25](WORK-BLOCKS.md#b00-25), [B00-26](WORK-BLOCKS.md#b00-26).

**Historical records linked:** 34; original text remains in legacy-reconciliation.json.

<a id="vm01"></a>

## VM01 — Video timeline, selection, layers, edit modes and undo

**State:** adapted. **Donor(s):** vme.

Recent ports include media/timeline multiselect and group drag, overwrite/insert/free, text styles/animations, motion presets, position copying, effect copy/paste, layer effects, clear and one-step undo. Layer-200 duplicate and split-keyframe fixes are source-only Claude audit changes, not installed by the last image. D26-C24: read-only R128/true-peak analysis and time-selected thumbnail artifact extraction are not equivalent to existing normalization/browser preview; B08-05 tracks disposition.

**Closure:** Preserve current source behavior; next delivery includes audit fixes. Exact remaining control usability is X06, not a reason to redo every passed editor test.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [vme:web/src](E:/video-maker-editor/web/src)
- [vme:bridge_project.py](E:/video-maker-editor/bridge_project.py)

AR source/evidence:

- [src/agent_rocko/ui/vme-timeline-edits.js](../../../../src/agent_rocko/ui/vme-timeline-edits.js)
- [src/agent_rocko/ui/vme-media-placement.js](../../../../src/agent_rocko/ui/vme-media-placement.js)
- [src/agent_rocko/ui/vme-edit-modes.js](../../../../src/agent_rocko/ui/vme-edit-modes.js)
- [src/agent_rocko/ui/vme-layers.js](../../../../src/agent_rocko/ui/vme-layers.js)

**Current work items:** [B00-33](WORK-BLOCKS.md#b00-33), [B08-05](WORK-BLOCKS.md#b08-05), [B10-01](WORK-BLOCKS.md#b10-01).

**Historical records linked:** 47; original text remains in legacy-reconciliation.json.

<a id="vm02"></a>

## VM02 — Effects, keyframes, render, live preview and finishing

**State:** partial. **Donor(s):** vme.

41 named donor static effects and supported keyframes are adapted; donor registry-only unsupported fields stay truthful. Live/saved preview, ffmpeg finishing, HQ scaling and CPU frame smoothing exist. Neural RIFE and AI upscale were declined; do not reopen weights/model downloads as missing mandatory ports. Control follow-up: D26-C04: Donor probes real hardware encoders, supports NVENC/QSV/AMF/VAAPI selection and a CPU fallback, and applies an explicit GPU index for NVENC. AR advertises libx264 CPU, auto resolves to CPU, and gpu_acceleration is explicitly deferred. Declining AI upscale/RIFE did not decline ordinary GPU encoding.

**Closure:** Reuse retained decoded-output/preview evidence. Verify only changed rendering behavior on next relevant update. See CONTROL-AND-PARAMETER-REVIEW.md for exact source references and closure requirements.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [vme:bridge_render_contract.py](E:/video-maker-editor/bridge_render_contract.py)
- [vme:bridge_services/render_jobs.py](E:/video-maker-editor/bridge_services/render_jobs.py)
- [vme:web/src](E:/video-maker-editor/web/src)

AR source/evidence:

- [src/agent_rocko/vme_ffmpeg_compiler.py](../../../../src/agent_rocko/vme_ffmpeg_compiler.py)
- [src/agent_rocko/vme_render_runtime.py](../../../../src/agent_rocko/vme_render_runtime.py)
- [src/agent_rocko/ui/vme-live-preview.js](../../../../src/agent_rocko/ui/vme-live-preview.js)
- [src/agent_rocko/finished_media_application_services.py](../../../../src/agent_rocko/finished_media_application_services.py)

**Current work items:** [B00-33](WORK-BLOCKS.md#b00-33), [B00-39](WORK-BLOCKS.md#b00-39), [B07-01](WORK-BLOCKS.md#b07-01), [B08-05](WORK-BLOCKS.md#b08-05).

**Historical records linked:** 52; original text remains in legacy-reconciliation.json.

<a id="vm03"></a>

## VM03 — Analyzed beats, beat editing, subtitles and TTS timeline

**State:** partial. **Donor(s):** vme.

Analyzed beat maps, manual BPM, beat cut/snap/split/montage, subtitle import and TTS sidecars are adapted. Earlier report listing only a BPM grid is superseded. Granular sample resynthesis remains separately deferred PORT19-31. Control follow-up: D26-C06: AR can generate Speech separately and place saved audio/caption/timing artifact IDs in the editor. It does not expose the donor workflow selecting text clips/track/all, generating their speech, replacing source text/captions by scope, and tracking resumable per-item results/retry/cancel. The project production compiler explicitly makes no provider calls. Manual artifact placement and preserved sidecars do not complete this workflow. D26-C08: Donor audio_track and mix resolve to the first clip on the selected track, not an analyzed mixed waveform. Its analyzed beat filter does not add half-beat interpolation; smoothing/randomness are normalized fields without consumers in the beat renderer. AR explicitly discloses these limits and builds verified events from individual clips with trim/placement. Therefore full mixed-waveform analysis, randomness and smoothing should not be silently promoted to required missing donor implementations. Existing generated audio can still be imported and analyzed as an artifact.

**Closure:** Keep artifact identity, revision and single-undo behavior. No donor beat-analysis reimplementation needed. See CONTROL-AND-PARAMETER-REVIEW.md for exact source references and closure requirements.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [vme:bridge_beats.py](E:/video-maker-editor/bridge_beats.py)
- [vme:bridge_tts.py](E:/video-maker-editor/bridge_tts.py)
- [vme:web/src](E:/video-maker-editor/web/src)

AR source/evidence:

- [src/agent_rocko/vme_beat_analysis.py](../../../../src/agent_rocko/vme_beat_analysis.py)
- [src/agent_rocko/ui/vme-beat-tools.js](../../../../src/agent_rocko/ui/vme-beat-tools.js)
- [src/agent_rocko/vme_subtitles.py](../../../../src/agent_rocko/vme_subtitles.py)
- [src/agent_rocko/vme_tts_sidecars.py](../../../../src/agent_rocko/vme_tts_sidecars.py)

**Current work items:** [B00-33](WORK-BLOCKS.md#b00-33), [B00-37](WORK-BLOCKS.md#b00-37), [B07-06](WORK-BLOCKS.md#b07-06), [B08-05](WORK-BLOCKS.md#b08-05).

**Historical records linked:** 30; original text remains in legacy-reconciliation.json.

<a id="vm04"></a>

## VM04 — Procedural audio, MIDI, soundfonts and synthesis

**State:** partial. **Donor(s):** vme.

Procedural recipes/effects/voices, MIDI and FluidSynth paths are adapted; include the eight synthesis-voice source files that a generic voices-data exclusion initially missed. Claude fixed short forms/repeated sections in source; seeded output changes are intentional. Audit2 fixes CR1 with an exact resolved-parameter cache key; current source is reviewed, and Claude supplies the neighbour/eviction regression evidence. D26-C23: donor random recipe selection by mood/energy/brightness/family and selection provenance is not bound; explicit recipe generation is retained.

**Closure:** Deliver source fixes with X02 and preserve existing MIDI/FluidSynth qualifications. Stored audio is unchanged; prior neighbour-cache-hit renders can differ correctly after this fix.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [vme:audiogen](E:/video-maker-editor/audiogen)
- [vme:audiogen/public.py](E:/video-maker-editor/audiogen/public.py)

AR source/evidence:

- [src/audiogen](../../../../src/audiogen)
- [src/agent_rocko/vme_audio_generation.py](../../../../src/agent_rocko/vme_audio_generation.py)
- [src/agent_rocko/vme_fluidsynth.py](../../../../src/agent_rocko/vme_fluidsynth.py)

**Current work items:** [B00-35](WORK-BLOCKS.md#b00-35), [B00-36](WORK-BLOCKS.md#b00-36), [B00-40](WORK-BLOCKS.md#b00-40), [B08-05](WORK-BLOCKS.md#b08-05), [B10-01](WORK-BLOCKS.md#b10-01).

**Historical records linked:** 2; original text remains in legacy-reconciliation.json.

<a id="vm05"></a>

## VM05 — Existing donor project import, relink and recovery

**State:** partial. **Donor(s):** vme.

AR project actions are capabilities/list/load/create/production_preview/production_create/replace/delete with immutable artifacts. Donor import_project accepts existing file/folder projects, tolerates missing media and reports relink work; separate recovery drafts exist. There is no equivalent migration/relink action in the AR public project contract. Audit2 A4 additionally confirms unreadable projects/backups cannot be overwritten or deleted through the current revision-required contract. Control follow-up: D26-C05: AR has guided exact timeline commands with preview and revision checks, plus raw canonical JSON replacement. Its canonicalProjectDifference reports changed/byte counts, not donor changed paths and before/after values. The replacement inspector has a text area and confirmation, without the donor snippet category/search/insert/replace library. These are expert authoring/review gaps, not missing raw JSON editing.

**Closure:** Bounded import into CAS with missing-media report, relink, conflict protection and recovery. For A4 prefer an explicit inventory-fingerprint-bound remove/quarantine action with visible confirmation, preserving readable-revision rules; do not silently replace an unreadable folder on ordinary save. Reconcile draft semantics without duplicating AR revision storage. See CONTROL-AND-PARAMETER-REVIEW.md for exact source references and closure requirements.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [vme:bridge_project.py](E:/video-maker-editor/bridge_project.py)
- [vme:bridge_http/domains/project.py](E:/video-maker-editor/bridge_http/domains/project.py)
- [vme:web/src](E:/video-maker-editor/web/src)

AR source/evidence:

- [src/agent_rocko/vme_project_store.py](../../../../src/agent_rocko/vme_project_store.py)
- [src/agent_rocko/vme_application_services.py](../../../../src/agent_rocko/vme_application_services.py)

**Current work items:** [B00-34](WORK-BLOCKS.md#b00-34), [B01-06](WORK-BLOCKS.md#b01-06), [B07-02](WORK-BLOCKS.md#b07-02), [B07-03](WORK-BLOCKS.md#b07-03), [B07-04](WORK-BLOCKS.md#b07-04), [B07-05](WORK-BLOCKS.md#b07-05).

**Historical records linked:** 47; original text remains in legacy-reconciliation.json.

<a id="vm06"></a>

## VM06 — Editor storage quotas, cache/orphan cleanup and WebView maintenance

**State:** partial. **Donor(s):** vme.

C062/C074/C075/C077 provide owner-scoped cleanup, protected outputs, interrupted import and experiment retention, WebView/Speech cache controls, plus shared-artifact total/category limits and active import reservations. Cross-owner persistent disk quota/retention remains open; private engine and component/model storage are not covered by the artifact budget. No automatic deletion of audit history or protected media.

**Closure:** Map every donor category to an existing safe AR owner or a new reviewed cleanup plan, exclude active/referenced data, show reclaim estimates and handle incomplete scan safely. Avoid a second competing quota authority.

**Evidence level:** See B07-07 C062/C074/C075/C077 receipts. Artifact budgets source/native UI and Windows/Linux ownership checks verified; native host delivery and broader quota disposition remain.

Donor/reference sources:

- [vme:bridge_storage.py](E:/video-maker-editor/bridge_storage.py)
- [vme:web/src/storage.js](E:/video-maker-editor/web/src/storage.js)

AR source/evidence:

- [src/agent_rocko/artifact_archive.py](../../../../src/agent_rocko/artifact_archive.py)
- [src/agent_rocko/vme_project_store.py](../../../../src/agent_rocko/vme_project_store.py)
- [src/agent_rocko/ui](../../../../src/agent_rocko/ui)
- [src/agent_rocko/artifact_staging.py](../../../../src/agent_rocko/artifact_staging.py)
- [src/agent_rocko/artifact_budget.py](../../../../src/agent_rocko/artifact_budget.py)
- [src/agent_rocko/workspace_materialization.py](../../../../src/agent_rocko/workspace_materialization.py)

**Current work items:** [B00-41](WORK-BLOCKS.md#b00-41), [B07-07](WORK-BLOCKS.md#b07-07).

**Historical records linked:** 4; original text remains in legacy-reconciliation.json.

<a id="vm07"></a>

## VM07 — Cloud image/video generation providers

**State:** adapted. **Donor(s):** vme, tq.

C076 adapts configured OpenAI image and xAI image/video APIs into owned durable jobs, bounded streaming input/output, CAS results and effective UI/model controls. Retired Sora is unavailable. Recovery never automatically repeats a billable generation. Desktop may manage all jobs; ordinary callers remain owner-scoped. Separate saved API credentials/billing are required.

**Closure:** If retained in required media scope, adapt credential-safe capability discovery, inputs, bounded jobs/cancel and CAS results using existing provider ownership; verify current official provider capability before implementation. No paid generation needed for this audit.

**Evidence level:** C076: artifacts/maintenance/four-donor-b07-hosted-20260927/RESULTS.md. Source/native UI fixture verification; no paid provider generation or installed qualification.

Donor/reference sources:

- [vme:bridge_ai_media.py](E:/video-maker-editor/bridge_ai_media.py)
- [tq:tools/creator_media_tools.py](E:/linux/template/app/apps/TQ_Server/tools/creator_media_tools.py)

AR source/evidence:

- [src/agent_rocko/hosted_media_contracts.py](../../../../src/agent_rocko/hosted_media_contracts.py)
- [src/agent_rocko/hosted_media_runtime.py](../../../../src/agent_rocko/hosted_media_runtime.py)
- [src/agent_rocko/hosted_media_worker.py](../../../../src/agent_rocko/hosted_media_worker.py)
- [src/agent_rocko/hosted_media_transport.py](../../../../src/agent_rocko/hosted_media_transport.py)
- [src/agent_rocko/hosted_media_application_services.py](../../../../src/agent_rocko/hosted_media_application_services.py)
- [src/agent_rocko/ui/hosted-media-panel.js](../../../../src/agent_rocko/ui/hosted-media-panel.js)

**Current work items:** [B00-38](WORK-BLOCKS.md#b00-38), [B07-08](WORK-BLOCKS.md#b07-08).

**Historical records linked:** 2; original text remains in legacy-reconciliation.json.

<a id="vm08"></a>

## VM08 — VME AI assistant facade and role/tool planning

**State:** adapted. **Donor(s):** vme.

Donor's separate chat/provider/session/install authority is replaced by AR master/creator roles. The 46 retained Linux VME tools retain explicit individual dispositions, including retired generic JSON-pointer mutation. AI media provider gap is VM07; complete cross-creator execution is TQ16.

**Closure:** Preserve all 46 tool records in reconciliation and avoid bringing up a second assistant server or Windows VME distribution.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [vme:bridge_orchestrator.py](E:/video-maker-editor/bridge_orchestrator.py)
- [vme:bridge_ai_production.py](E:/video-maker-editor/bridge_ai_production.py)
- [vme:docs/ai_skills](E:/video-maker-editor/docs/ai_skills)
- [vme:contracts/generated/http_routes.v1.json](E:/video-maker-editor/contracts/generated/http_routes.v1.json)

AR source/evidence:

- [src/agent_rocko/harness_routing.py](../../../../src/agent_rocko/harness_routing.py)
- [src/agent_rocko/vme_production.py](../../../../src/agent_rocko/vme_production.py)
- [config/product/four-donor-behavior-dispositions.json](../../../../config/product/four-donor-behavior-dispositions.json)

**Current work items:** [B00-38](WORK-BLOCKS.md#b00-38).

**Historical records linked:** 37; original text remains in legacy-reconciliation.json.

<a id="x01"></a>

## X01 — Claude/Grok audit fixes and five review regressions

**State:** repair. **Donor(s):** tq, tts, vme, omni.

33 production files across audit1/audit2 (25 Python/JS, eight native) are newer than the installed image. Audit2 CR1/CR2/CR3 and native CR5 fixes are present, with supplied diffs reverse-applicable and source changes reviewed. CR4 QEMU blocking reads/deadline stays open; original bug F2 is not fully repaired on that fallback. Original 27 bugs/18 performance records and six audit2 findings are retained individually.

**Closure:** Deliver the repaired CR1-CR3/CR5 only after relevant X02 acceptance. Account for unused fallback CR4 and POSIX-only F22 without claiming them fixed. Native changes need link/native tests/launch; do not revert memory-safety fixes to regain the fast build path. New cleanup issues are X08.

**Evidence level:** Earlier review's CR1-CR3 failures are historical. Current source/diff review confirms fixes; Claude reports 625+99+33 overlapping scoped test groups and a standalone 10-case sentinel check. These are attributed, not rerun or added into a unique-test total; no linked native qualification yet.

Donor/reference sources:

- [AR:2026-09-26-PORT19-GROK-AUDIT-CLAUDE-HANDOFF.md](../../../../2026-09-26-PORT19-GROK-AUDIT-CLAUDE-HANDOFF.md)
- [AR:2026-09-26-PORT19-GROK-AUDIT-CODEX-REVIEW.md](../../../../2026-09-26-PORT19-GROK-AUDIT-CODEX-REVIEW.md)

AR source/evidence:

- [src/audiogen/synth/effects/time.py](../../../../src/audiogen/synth/effects/time.py)
- [src/agent_rocko/connectors/runtime.py](../../../../src/agent_rocko/connectors/runtime.py)
- [src/agent_rocko/bounded_subprocess_output.py](../../../../src/agent_rocko/bounded_subprocess_output.py)
- [native/windows_host/src/linux/qemu_backend.c](../../../../native/windows_host/src/linux/qemu_backend.c)
- [native/windows_host/src/main.c](../../../../native/windows_host/src/main.c)
- [native/windows_host/src/gui/webview_gui.c](../../../../native/windows_host/src/gui/webview_gui.c)

**Current work items:** [B00-09](WORK-BLOCKS.md#b00-09), [B09-06](WORK-BLOCKS.md#b09-06), [B09-07](WORK-BLOCKS.md#b09-07), [B10-01](WORK-BLOCKS.md#b10-01), [B10-02](WORK-BLOCKS.md#b10-02).

**Historical records linked:** 37; original text remains in legacy-reconciliation.json.

<a id="x02"></a>

## X02 — Installed/source identity and next release

**State:** qualification. **Donor(s):** tq, tts, vme, omni.

One combined image was built/activated before Claude audit1/audit2 edits. Activation completed; no build is currently pending from this audit. Frozen candidate and active image must not be conflated with the 33 reviewed source-only production files. TTS engine payload identity changes at next catalog transition. Broad historical 'source backlog complete' applied to a subset and is superseded by this comparison.

**Closure:** After a coherent repair/port batch, one necessary build/installed verification; native audit edits preclude claiming a source-only fast path ships the complete fix set. Do not rebuild for this scorecard.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [AR:2026-09-26-PORT19-FINAL-DELIVERY.md](../../../../2026-09-26-PORT19-FINAL-DELIVERY.md)
- [AR:2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md](../../../../2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md)

AR source/evidence:

- [2026-09-26-PORT19-GROK-AUDIT-CODEX-REVIEW.md](../../../../2026-09-26-PORT19-GROK-AUDIT-CODEX-REVIEW.md)
- [artifacts/maintenance/port19-final-readiness](../../../../artifacts/maintenance/port19-final-readiness)

**Current work items:** [B10-02](WORK-BLOCKS.md#b10-02), [B10-03](WORK-BLOCKS.md#b10-03), [B10-04](WORK-BLOCKS.md#b10-04).

**Historical records linked:** 4; original text remains in legacy-reconciliation.json.

<a id="x03"></a>

## X03 — Media library cold/detail request latency

**State:** repair. **Donor(s):** omni, vme.

Installed first Media request and selected-item detail timed out; later request returned in 4.988 s. application.audit.slow spans of 7,554.8/5,518 ms are evidence to investigate, not proof that media indexing is the cause.

**Closure:** Measure one cold/detail request chain, repair demonstrated cause, verify responsive result/error. Avoid repeated broad screenshots and speculative indexing rewrite.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [AR:2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md](../../../../2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md)

AR source/evidence:

- [artifacts/maintenance/port19-final-readiness](../../../../artifacts/maintenance/port19-final-readiness)

**Current work items:** [B00-17](WORK-BLOCKS.md#b00-17), [B08-01](WORK-BLOCKS.md#b08-01).

**Historical records linked:** 1; original text remains in legacy-reconciliation.json.

<a id="x04"></a>

## X04 — Music and Audio placement layout

**State:** repair. **Donor(s):** omni.

Native screenshots show overlapping placement/offload labels and cramped fields even at wide width. This is a real installed UI issue, separate from source parameter omissions.

**Closure:** Small layout fix, native screenshot at wide and narrow widths, confirm controls remain usable; avoid unrelated restyling or toasts.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [AR:2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md](../../../../2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md)

AR source/evidence:

- [src/agent_rocko/ui/creative-workspaces.js](../../../../src/agent_rocko/ui/creative-workspaces.js)
- [artifacts/maintenance/port19-final-readiness](../../../../artifacts/maintenance/port19-final-readiness)

**Current work items:** [B00-36](WORK-BLOCKS.md#b00-36), [B08-02](WORK-BLOCKS.md#b08-02).

**Historical records linked:** 1; original text remains in legacy-reconciliation.json.

<a id="x05"></a>

## X05 — Remaining performance and durability tradeoffs

**State:** decision. **Donor(s):** tq, tts, vme, omni.

Preserve all 18 original performance findings. Four fixed, F8 partly mitigated, other designs not silently closed. Highest remaining architectural concern is replay/re-hash of the full conversation on every turn (F15). Broker retention, fsync batching, per-job locks, bounded copies and polling each need measured benefit; they are not all urgent donor-port defects. Current reference note: the original grok_audit/performance-audit.md is no longer present; the retained Claude review and C070 dispositions are linked explicitly, not presented as a reconstructed original.

**Closure:** Prioritize measured user latency and memory/disk growth; retain durability and contracts. Do not undertake 14 speculative refactors merely to inflate completion.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [AR:2026-09-26-PORT19-GROK-AUDIT-CLAUDE-HANDOFF.md](../../../../2026-09-26-PORT19-GROK-AUDIT-CLAUDE-HANDOFF.md)

AR source/evidence:

- [src/agent_rocko/conversation_authority.py](../../../../src/agent_rocko/conversation_authority.py)
- [src/agent_rocko/execution_archive_sources.py](../../../../src/agent_rocko/execution_archive_sources.py)
- [artifacts/maintenance/four-donor-b09-performance-20260927/RESULTS.md](../../../../artifacts/maintenance/four-donor-b09-performance-20260927/RESULTS.md)

**Current work items:** [B09-05](WORK-BLOCKS.md#b09-05), [B11-02](WORK-BLOCKS.md#b11-02).

**Historical records linked:** 19; original text remains in legacy-reconciliation.json.

<a id="x06"></a>

## X06 — Exact user-control, default and visibility comparison

**State:** partial. **Donor(s):** tq, tts, vme, omni.

The source audit now reconciles all749 inventoried route registrations and37 historic UI surfaces, with exact field evidence and explicit absent/replaced/deferred dispositions. Dynamic profile/settings, Omni lifecycle/chat and video animation/provider residuals are resolved in DYNAMIC-FIELD-COMPARISON.md. Source comparison completeness is separate from open implementation gaps and native installed UI qualification; see32 findings and107 stable work items.

**Closure:** Source-comparison gate closed by B00-42/C012. Preserve per-item source/verification/delivery status; qualify only affected installed UI flows when their implementation is delivered.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [AR:config/migration/ui-control-transfer-ledger.json](../../../../config/migration/ui-control-transfer-ledger.json)

AR source/evidence:

- [src/agent_rocko/ui](../../../../src/agent_rocko/ui)
- [docs/reports/audits/2026-09-26-four-donor/parameter-comparison.json](../../../../docs/reports/audits/2026-09-26-four-donor/parameter-comparison.json)

**Current work items:** [B00-01](WORK-BLOCKS.md#b00-01), [B00-02](WORK-BLOCKS.md#b00-02), [B00-03](WORK-BLOCKS.md#b00-03), [B00-04](WORK-BLOCKS.md#b00-04), [B00-42](WORK-BLOCKS.md#b00-42).

**Historical records linked:** 42; original text remains in legacy-reconciliation.json.

<a id="x07"></a>

## X07 — Legacy readiness items, role-fit, recovery and portability

**State:** qualification. **Donor(s):** tq, tts, vme, omni.

All 36 PORT19 records and other identified scorecard table items are retained. Native cold start, effective runtime introspection, local/Grok worker/reviewer fit, wider backup/restore and crash recovery are qualification/legacy concerns; some already have installed evidence and must not be reset by an older paragraph. The known full-suite baseline failures remain distinct from new failures.

**Closure:** Use latest evidence to close exact residuals, preserving prior closure history. No open-ended 10/10 harness campaign or repeated unchanged broad suite.

**Evidence level:** Source comparison; installed equivalence is not newly tested

Donor/reference sources:

- [AR:2026-09-06-OVERALL-READINESS-SCORECARD.md](../../../../2026-09-06-OVERALL-READINESS-SCORECARD.md)
- [AR:HARNESS-MASTER-OVERVIEW.md](../../../../HARNESS-MASTER-OVERVIEW.md)

AR source/evidence:

- [docs/reports/audits/2026-09-26-four-donor/legacy-reconciliation.json](../../../../docs/reports/audits/2026-09-26-four-donor/legacy-reconciliation.json)
- [2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md](../../../../2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md)

**Current work items:** [B00-13](WORK-BLOCKS.md#b00-13), [B09-03](WORK-BLOCKS.md#b09-03), [B09-04](WORK-BLOCKS.md#b09-04), [B10-04](WORK-BLOCKS.md#b10-04), [B11-08](WORK-BLOCKS.md#b11-08), [B11-09](WORK-BLOCKS.md#b11-09), [B11-10](WORK-BLOCKS.md#b11-10).

**Historical records linked:** 44; original text remains in legacy-reconciliation.json.

<a id="x08"></a>

## X08 — Audit2 lifecycle, completion delivery and retention residuals

**State:** repair. **Donor(s):** tts, tq.

D26-R1 reproduced: new periodic TTS cleanup stores its thread before start, then stop tries joining an unstarted thread; after a timed-out join it forgets a still-running thread and permits a second sweep. D26-R2 static retention risk: age/temp-prefix/donor-running status do not prove AR durable artifact completion or recovery no longer needs the job. Audit2 A5 confirms completion delivery can die while runtime stays running, and A6 confirms per-worker TTS stdout logs remain unbounded. C013 implementation update: D26-R1/D26-R2/A6 are repaired and source-tested under B01-01/02/04; A5 completion-delivery health/recovery remains open. Job records are retained until existing explicit durable deletion, and worker logs now rotate through the existing bounded subprocess log owner. C014 update: A5/B01-03 is now repaired and source-tested: bounded pre-dispatch retries, fail-closed integrity handling, public service health and inline workflow feedback. B01-01/02/03/04 await combined delivery; related B01-05/06/07 remain open.

**Closure:** Retain/reap exact cleanup-thread ownership through failed start and timed-out stop. Coordinate private-job reclamation with AR durable completion/recovery ownership. Give failed completion delivery visible health and bounded recoverable handling without infinite retries of integrity errors. Bound worker logs through an engine-compatible lifecycle helper. A3/A4 are linked to OM08/VM05; no stored data was deleted during this audit.

**Evidence level:** Two bounded probes compile the exact new cleanup methods without importing/starting the gateway; both expose D26-R1. D26-R2 is static and explicitly acknowledged in audit2 behavior notes, not a live data-loss reproduction. A5/A6 current paths inspected. C013 RESULTS.md records targeted tests and source-only closure; B10 delivery remains pending. C014 adds27 backend and128 UI checks plus two native WebView source-preview screenshots, without installed qualification.

Donor/reference sources:

- [AR:2026-09-26-PORT19-CLAUDE-AUDIT2-HANDOFF.md](../../../../2026-09-26-PORT19-CLAUDE-AUDIT2-HANDOFF.md)
- [AR:docs/reports/audits/2026-09-26-four-donor/audit2-source-review.json](../../../../docs/reports/audits/2026-09-26-four-donor/audit2-source-review.json)

AR source/evidence:

- [engines/tts_server/server/job_manager.py](../../../../engines/tts_server/server/job_manager.py)
- [engines/tts_server/server/worker_manager.py](../../../../engines/tts_server/server/worker_manager.py)
- [src/agent_rocko/workflow_completion_delivery.py](../../../../src/agent_rocko/workflow_completion_delivery.py)
- [src/agent_rocko/orchestration_workflow_runtime.py](../../../../src/agent_rocko/orchestration_workflow_runtime.py)

**Current work items:** [B00-32](WORK-BLOCKS.md#b00-32), [B01-01](WORK-BLOCKS.md#b01-01), [B01-02](WORK-BLOCKS.md#b01-02), [B01-03](WORK-BLOCKS.md#b01-03), [B01-04](WORK-BLOCKS.md#b01-04), [B01-07](WORK-BLOCKS.md#b01-07).

**Historical records linked:** 5; original text remains in legacy-reconciliation.json.
