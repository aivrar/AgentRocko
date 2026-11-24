# TQ Server — controls and workflow comparison

Static HTML has458 real parsed controls; the older578 literal-site census also includes HTML strings embedded in scripts. Both inventories are retained; neither is a runtime acceptance count. Exact attributes/options/selected states live in `tq-html-control-details.json`, the29 loader inputs retain their existing typed semantic review, and script-generated settings/profile/model behavior is addressed below.

**D26-C28:** useful donor native-CLI settings need a deliberate guided contract or disposition; source-level support for a CLI is not parity for every donor runtime setting.

<a id="model-hub"></a>

## model-hub

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Search/type/sort/client filter | ui.html:4240-4262: gguf/vllm/vllm-gptq/vllm-awq; downloads/likes/trendingScore/lastModified | model_hub.read:search/info; ui/model-workspaces.js Library — AR exposes types gguf/safetensors/gptq/awq/all and sorts downloads/likes/createdAt/lastModified. Donor vllm labels are adapted; trendingScore is absent (createdAt is not its equivalent). Repository metadata/files exist; model-card README is absent. Missing useful filters/README remain B02-05. | B02-05 |
| Selected file/repo snapshot/direct URL/destination/cancel/delete | ui.html Model Hub; shared/hub.py | model_hub.read:download_review; model_hub.manage:download/cancel; managed inventory — Selected files/reviewed snapshot use shared cache; arbitrary host destination/distro path intentionally replaced. Raw URL, README and safe referenced model removal require explicit disposition. HF/gated/Xet qualification is separate. | B02-05, B09-02 |

<a id="llama-cpp-loader"></a>

## llama-cpp-loader

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Model/build/projector | lc-model/runtime-build/mmproj/use-mmproj | model_binding and qualified stock/Buun engine choices — Raw paths become managed identities. Rotor/Prism excluded by user decision. Missing mmproj/use-projector binding is confirmed; do not expose unsupported vision. | B02-01 |
| GPU/layers/tensor split/context/slots/port | lc-gpu/ngl/tensor-split/ctx/np/port; context4096,slots8 in static donor markup | ui/model-workspaces.js:3150-3370; inference_model_contracts.py; context512..2097152,slots1..64 — UUID placement/owned port/total-shared llama context explicitly improve identity and budget clarity. Stock can split; Buun VBR single-GPU constraint retained. AR form32768context and GPU layers0 versus all-capable backend need intentional default review, not copied optimistic presets. | B02-04 |
| KV modes/K/V types/Flash Attention/threads/batch | lc-cache-mode symmetric/k_only/custom,lc-cache-k/v,lc-fa,lc-threads,lc-batch | loader-parameter-comparison.json29 source_review rows; typed load form — Exact fork-supported enums/constraints already recorded; reject invalid VBR combinations. Unsupported donor cache variants from excluded forks are not mandatory additions. Thread/batch/resource bounds remain explicit. | B02-04 |
| Temperature/top-p/top-k/min-p/Jinja/reasoning/budget/parser/extra arguments | lc-temp/topp/top-k/min-p/jinja/reasoning/reasoning-budget/tool-parser/extra | Load tool_template/reasoning(auto/off/on)/budget; inference sampling contract — Parser hint in donor only enables Jinja; not a missing parser implementation. Sampling per invocation differs from editable runtime defaults. Arbitrary extra_args intentionally unavailable; useful typed controls require B02-04 disposition. | B02-04 |
| User preset CRUD/resource profiles/qualified-vs-auxiliary | preset-llamacpp,resource-profile-llamacpp,lc-responsibility | versioned fleet catalog, load review and workload role/capability routing — Qualified-role labels do not prove model quality. Fixed catalog presets are not equivalent to donor save/load/delete of a user configuration. | B02-04, B09-03 |

<a id="vllm-loader"></a>

## vllm-loader

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Model/device/port/dtype/quantization/KV/context/sequences/GPU utilization | vl-* static choices in tq-html-control-details.json | typed inference contract and UI; loader-parameter-comparison.json — Runtime-supported precision/quantization/cache and bounded per-request context/sequences are source-bound. Donor plugin-only dtype names require actual engine support, not option-copying. | B02-04 |
| Prefix caching/eager/trust-remote-code/reasoning/parser/multimodal limits | shared/fleet_http.py:25-239; typed29-parameter comparison | Typed trust confirmation and bounded load review — mm_processor_kwargs and limit_mm_per_prompt are missing; cannot silently drop them. Extra CLI strings remain forbidden; explicit fields only. | B02-02 |
| Model browser/usage/context/recipe match/delete; runtime setup/update; saved presets | ui.html panel-vllm; vllm_services/models.py,updates.py | Managed model/component catalog and reservations — Immutable install/enable replaces in-place pip upgrade. Model files are not deleted while bound; saved user preset behavior remains distinct. | B02-04, B02-05, B09-01 |

<a id="remote-native-cli-lmstudio"></a>

## remote-native-cli-lmstudio

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Provider/base URL/local permission/credential/model override/context/concurrency | rm-provider/base-url/allow-local-url/credential/model/model-override/context-length/max-concurrent | ui/endpoint-settings.js; provider_credentials.py and endpoint fleet — Exact URL-bound secrets and privacy/local routing retained; context user limit and request slots are distinct. Donor proxy port9100..9199 is internal transport, not a missing user-facing need. |  |
| CLI transport/model/reasoning/context/capacity/auth/import/logout/update/status | remote_api/models.py runtime routes; rm-runtime-effort/context | harness_settings.py CLI_FIELDS; native_cli_runtime.py; settings update panel — Typed transport/model/reasoning/context/capacity retained. Grok/Codex startup updates explicit; source snapshot is not proof of the latest upstream model list or live auth. | B09-03 |
| CLI service tier/sandbox/network/session/turn/time limits/tool profile/web/skills/self-check/helper controls | rm-runtime-mode/sandbox/network/service-tier/subagents/fleet-helpers/session/max-turns/timeout/tool-profile/best-of/web/skills/self-check/fleet | native_cli_provider.py and AR outer orchestration/permissions; limited persisted CLI_FIELDS — D26-C28: no one-to-one guided settings contract for these donor controls. Native-team and bypass behavior must not reintroduce a second execution authority. Best-of is already fixed1 in donor. Disposition of useful service tier, turn/deadline/session and capability choices needs explicit work, not generic CLI support claims. | B03-09 |
| LM Studio load-new/attach/exact instance/device/main GPU/split/offload/context/TTL | rm-lms-* in tq-html-control-details.json | ui/lm-studio-workspace.js public SDK lifecycle and API inference — Public load/unload/config fields mapped; exact owned instance and attached-instance ownership must remain visible. GPU offload has guided values/help. No inference over the SDK required. |  |
| LM Studio eval/physical batch/parallel/unified KV/cache/seed/RoPE/experts/mmap/keep-memory/strict VRAM/Flash | remote_api/lmstudio SDK adaptation; existing D26-C03 exact review | Public SDK1.5.0 contract inspected locally; unsupported extensions explicit — Private donor monkeypatch provided parallel/unified-KV/physical-batch fields; AR currently one active request per owned instance. Keep unsupported choices visible with reasons; do not copy unproven private APIs. Other public load options are not missing. | B02-03 |

<a id="engine-logs-debug"></a>

## engine-logs-debug

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Start/stop/update/status/tail/stream/debug search/clear | ui.html log-area/dbg-search and service log/stream factory | Model/component lifecycle, operation logs and runtime diagnostics — Lifecycle/events present. Per-engine stdout/stderr tails are not the operation log; bounded log access/filter/clear-view requires explicit B03-07 disposition. | B03-07 |

<a id="chat-agent-workspace"></a>

## chat-agent-workspace

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Send/stop/composer/system prompt/max reply/target/profile/model/reasoning | chat-*/chat-ui-* duplicated embedded+overlay controls | ui/orchestrator-workspaces.js shared chat and route configuration — One chat authority replaces duplicated panes; enter/shift-enter and activity are retained. Donor system-prompt override/profile selectors and per-turn TQ reasoning policy are not all equivalent to AR route/model reasoning; missing useful configuration stays B03-01. | B03-01 |
| History search/fork modes/memory scope/directives | chat-sessions-* and chat-ui-sessions-* | Durable AR history/execution archive, context checkpoints, grants and scoped memory — Search and archive exist; fresh/fork-conversation/fork-experiment/resume-summary/sterile and cross-session directives need exact scope-preserving disposition. No unscoped global memory required. | B03-02, B03-08 |
| Workspace search/path/describe/diff/run/debug | chat-ui-workspace-search/path and workspace drawer | implementation.search plus owned workspace checkpoints/experiments — Self-repository index does not prove arbitrary authorized workspace index/run/debug parity. Donor npm preview/listener explicitly rejected. | B03-02 |
| Optional resizable Canvas/ask changes/media/browser | chat-canvas-*/chat-ui-canvas-* | ui/canvas-workspace.js and canvas-browser-tools.js — Side-by-side artifact Canvas present through shared authority. Exact owned-URL/media handoff and grounded browser workflows remain separate tasks. | B03-03, B03-05 |
| Tool drawer/filter; connectors OAuth/token/scopes/account state | chat-tools-filter and chat-ui-connectors-drawer | Mediated tool catalog; connector_application_services.py; governance UI — Tool visibility and connector account policies source-bound. Token/browser login source fixes still await combined delivery. | B03-01, B10-01 |

<a id="fleet-patterns-gates-tools-memory"></a>

## fleet-patterns-gates-tools-memory

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Fleet inventory/filter/load/unload/cache-on-unload/preset save/load | log-fleet; fleet-* | inference_model_fleet.py, fleet presets and resource broker — Scoped model ownership and admission retained; automatic host cache-drop/orphan-adoption policy not copied. User presets/cache choices remain explicit. | B02-04 |
| Dynamic workers/reviewers/goals/plans/operation steering | agent operation endpoints and managed supervisor | orchestrators.manage and workflow/operation journals — Core bounded delegation/review/repair exists; D26-C25 checklist revision and reviewer-task acceptance controls remain. Planning is opt-in; do not force tasklists for simple requests. | B03-08 |
| Profiles edit/build/YAML/permissions/tools/context/budgets/fallbacks/middleware | pe-* and pb-* controls; exact attributes in HTML detail file | Qualified profile/skill library, grants and typed routing — Source preservation != editable profile parity. User tool floors/exact/disallowed, inheritance, model/fallback/context and bounded budget choices require B03-01; allow/ask/deny must map to AR authority, never bypassPermissions. Research learning/critic toggles are not mandatory. | B03-01 |
| Gate approvals; tool list/performance; slash commands | log-gates/log-tools/slash-input | Canonical approval receipts, effect policy and typed tools — Approvals must be exact and durable. Donor slash aliases/tool-performance display are affordances, not independent execution authority; review useful shortcuts/observability under B03-01/07. | B03-01, B03-07 |
| Memory blocks/knowledge confidence and validity/episodes/embedding choices | log-memory,mem-*,agent-embedding-source | Permission-scoped capsule memory/history and explicit cleanup policies — User-approved adaptation stands: no mandatory global vector service. Donor knowledge category/confidence/time-validity controls are not all represented by a text-memory save; retain exact lifecycle/export/import disposition under the same scope. | B03-01 |
| Debate/committee/ToT/PRM/LoRA/benchmark/SkillForge/optimizer controls | log-patterns:5723-5868 | Preserved research source and production workflow engine — Research patterns explicitly deferred. Do not count inactive donor flags/prototypes as working required features or as proven AR capabilities. |  |

<a id="terminal-command"></a>

## terminal-command

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Run host command/timeout/console; file browser | terminal-input and shared/system.py handle_exec; fb-overlay | Owned mediated workspace command tools and operation evidence — Arbitrary global shell is deliberately narrowed. Useful compile/run/test/debug remains under authorized workspaces; no raw donor host-shell bypass. | B03-02 |

<a id="settings"></a>

## settings

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Default profile/GPU, debug visibility/show all profiles/test fixtures | ui.html:31581-31628 dynamic preference pane | AR settings and Models capacity/load workspace — Scoped defaults versus local display preferences need explicit mapping. Do not copy donor hidden fixture/profile UI wholesale or treat most-free-GPU heuristic as guaranteed fit. | B03-01, B02-04 |
| Experimental kill switches/locked-managed settings | ui.html:31636-31723; _agent_config public keys | Typed settings definitions and reviewed component/capability state — No general mutable env switch bypass. Active useful guard policy must be explicit; experimental training/learning flags remain deferred. | B03-07 |
| Capacity estimator/GPU quant/context/agents; RAG GC; HAR/codegen/worktree inspectors | ui.html:31733-31848 dynamic tools pane | Models capacity review, history cleanup preview, browser artifacts, owned workspace evidence — Estimator inputs are not automatic load authority. TurboQuant planning respects actual fork/device limits; preserve referenced history/outputs. Research inspector buttons stay deferred; useful host diagnostics remain B03-07. | B02-04, B03-07 |
| Help/docs/shortcuts/shutdown/update/portable shell | ui.html:32348ff and shell controls | Shared AR help/product state/native guardian — Unified portable shell replaces donor app window; startup/shutdown qualification remains delivery work. Duplicate document viewer/static/favicon routes are not new product gaps. | B10-04 |

<a id="shadow-operations-dashboards"></a>

## shadow-operations-dashboards

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Six isolated dashboard prototypes and companion components | isolated_side_work/*/app | AR operation/workflow/settings views — Explicit research/nonproduction disposition; pages are not claimed active donor features or mandatory duplicated UI. |  |
