# TQ UI donor audit for Agent Rocko

Date: 2026-08-29

## Scope and authority

This is a read-only donor audit of the TQ user interface at
`E:\linux\template\app\apps\TQ_Server`. It covers the primary `ui.html`,
TQ-local UI planning and architecture documents, and all six projects under
`isolated_side_work`. It does not claim that any TQ feature was exercised at
runtime.

No TQ server, bridge, browser session, model, CLI runtime, GPU task, download,
or API request was started. The counts below are static migration-coverage
evidence, not runtime qualification.

The authoritative current UI is:

- `E:\linux\template\app\apps\TQ_Server\ui.html`: 1,584,417 bytes and
  32,897 physical lines;
- the static markup ends at the `<script>` on line 6,768, after which nearly
  all application behavior remains in the same file;
- the tiny `pages/dashboard.html` and `pages/settings.html` files are not
  alternate implementations. They are broken generic placeholders and must
  be retired.

## Executive conclusion

TQ has a substantial, mature control surface whose capability coverage should
be preserved. Its current page structure should not be copied into AR.

The strongest donor capabilities are:

- Model Hub search, inspection, download, progress, and cancellation;
- complete llama.cpp, vLLM, remote-provider, native CLI, and LM Studio load
  controls;
- fleet, route, capacity, status, update, recovery, and shutdown controls;
- Chat, Canvas, artifacts, tools, connectors, sessions, workspaces, memory,
  profiles, and managed operations;
- rich activity, routing, peer, token, and process visibility;
- quality gates, tool performance, evaluation, skills, training, incident,
  and governance concepts.

The central incompatibility with the new AR product is frontend workspace
ownership. TQ has one global `Chat` singleton, one selected profile, one active
session, one attached managed operation, one message array, and one Canvas
state. It does **not** currently provide independently persistent, switchable
CEO and sub-orchestrator workspaces. The backend session, operation, workspace,
memory, and control-plane primitives are much closer to what AR needs than the
frontend is.

AR should therefore port TQ behavior through typed components and adapters,
not transplant the monolithic DOM and singleton state.

## Static census and selector audit

### Whole-page counts

Static markup before the script contains:

- 644 literal IDs, all unique;
- 458 literal interactive controls:
  - 232 buttons,
  - 134 inputs,
  - 72 selects,
  - 20 textareas;
- no literal `<form>` elements;
- 400 inline event attributes;
- 303 controls with IDs;
- 155 controls without IDs, all of which have inline event handlers.

Including HTML generated inside JavaScript template strings, there are 736
literal `id=` occurrences. The generated Settings templates add 40 literal IDs
and 25 literal controls: 15 buttons, 7 inputs, and 3 selects.

### Static wiring checks

The static checks found:

- no duplicate ID in the initial document;
- no ID-bearing static control lacking both an inline event and a literal
  script reference;
- no ID-less static control lacking an inline event;
- 179 unique function/method symbols called by inline handlers, all matched by
  a global definition, `Chat` method, or browser builtin through a conservative
  static-definition pass;
- 355 unique literal `getElementById` or simple `#id` query references;
- 49 such references absent from initial markup, all attributable to generated
  UI after inspection rather than a confirmed missing node.

The generated-only references include:

- `add-instance-menu` and `remote-routes-details`;
- `chat-streaming-msg`, `chat-streaming-meta`, and
  `chat-streaming-content`;
- `chat-ui-workspace-packet-state`;
- `dialog-input` and `toast-stack`;
- the generated Settings pane and its preference IDs;
- generated Tool, RAG, HAR, codegen, worktree, LoRA, PRM, skill, benchmark,
  and TurboQuant-planner IDs.

This does not prove runtime correctness. It means there was no confirmed
static orphan among the controls inspected.

### Area census

| Donor source area | Lines | IDs | Controls | AR destination |
| --- | ---: | ---: | ---: | --- |
| Header and Model Hub | 4,186-4,271 | 23 | 20 | Global shell and Models > Library |
| llama.cpp loader | 4,291-4,650 | 45 | 37 | Models > Configure/Load |
| vLLM loader | 4,657-4,893 | 35 | 27 | Models > Configure/Load |
| Remote/native/LM Studio loader | 4,901-5,281 | 103 | 74 | Models plus Providers & Accounts |
| Log navigation and Debug filters | 5,313-5,360 | 10 | 17 | Operations > Diagnostics |
| Embedded Chat and Agent area | 5,361-5,654 | 115 | 74 | Chat and Work |
| Fleet | 5,655-5,693 | 8 | 9 | Models and Operations |
| Patterns | 5,697-5,877 | 33 | 37 | Work, Skills, Evaluate, Advanced |
| Gates, Tools, and Memory | 5,880-5,988 | 33 | 17 | Operations and contextual workspace |
| Fullscreen Chat | 5,992-6,378 | 139 | 89 | Retire duplicate DOM; preserve behavior |
| Profile editor and AI builder | 6,389-6,614 | 48 | 46 | Agents & Orchestration settings |
| Terminal command | 6,619-6,624 | 2 | 2 | Optional Advanced/Developer |
| Static Settings shell | 6,635-6,766 | 38 | 6 | Unified Settings shell |
| Generated Settings content | 31,590-32,420 | 40 | 25 | Redistribute by ownership |

## Disposition legend

- **Preserve**: retain the capability and its important parameters.
- **Improve**: preserve behavior but redesign the interaction or state model.
- **Unify**: move it under an AR-wide authority shared with other donors.
- **Optional**: show or install only when the capability exists or an advanced
  user enables it.
- **Compatibility**: retain endpoint/config compatibility behind an adapter,
  but do not make the donor surface authoritative.
- **Retire**: do not carry the implementation or surface forward.

## Complete major-tab disposition

| TQ major area | Disposition | AR placement and rationale |
| --- | --- | --- |
| Models top-level view | Preserve, improve, unify | `Models`; separate Library, Install, Configure, Loaded, Routes, and Capacity |
| Terminal top-level view | Optional, compatibility | `Operations > Diagnostics > Terminal` or Developer mode only |
| llama.cpp service tab | Preserve, compatibility | Model-engine configuration under `Models`; keep exact load keys |
| vLLM service tab | Preserve, optional, compatibility | Same; optional engine installation rather than default bloat |
| Remote service tab | Preserve, improve, unify | Model routes under `Models`; credentials and accounts under Settings |
| llama.cpp log tab | Preserve, unify | One shared job/log viewer filtered to engine instance |
| vLLM log tab | Preserve, unify | Same shared viewer |
| Remote log tab | Preserve, unify | Same shared viewer |
| Chat log tab / embedded Chat | Preserve, improve | One AR Chat component scoped to selected orchestrator workspace |
| Fullscreen Chat overlay | Retire implementation | One responsive/detachable Chat view, not a second DOM tree |
| Agent tab | Preserve, improve, unify | `Work` and contextual orchestrator inspector |
| Debug tab | Preserve, optional | `Operations > Diagnostics` |
| Memory tab | Preserve, unify | Contextual Memory plus `Operations > Context` and Settings policy |
| Tools tab | Preserve, unify | Contextual tools plus `Operations > Observe` |
| Fleet tab | Preserve, improve, unify | Loaded models/routes in Models; health and queue in Operations |
| Patterns tab | Preserve selectively, improve | Methods, Skills, Evaluate, and Advanced; no crowded global tab |
| Gates tab | Preserve, unify | `Operations > Inbox / Approvals`, with global badge and operation links |
| Preferences Settings | Preserve, unify | `Settings > General`, `Models & Compute`, and `Agents & Orchestration` |
| Quality Settings | Preserve, improve | `Settings > Quality & Safety` plus Operations status |
| Tools Settings | Preserve, relocate | Planner to Models; maintenance/performance to Operations; catalogs to owners |
| Help Settings | Preserve, unify | Welcome/Help and API documentation |
| Placeholder `pages/dashboard.html` | Retire | Broken generic placeholder |
| Placeholder `pages/settings.html` | Retire | Broken generic placeholder |
| Model Meter shadow | Preserve concept, improve adapter | `Operations > Observe` |
| Context/Memory shadow | Preserve concept, improve adapter | `Operations > Observe > Context` |
| Evaluation shadow | Preserve concept, improve adapter | `Operations > Evaluate` |
| Incident shadow | Preserve concept, improve adapter | `Operations > Incidents` |
| Governance shadow | Preserve concept, improve adapter | `Operations > Govern` |
| Training shadow | Preserve concept, optional | `Operations > Training` only when trainer capability is installed |

## Current shell and navigation

The global header at `ui.html:4186-4192` exposes:

- Model Hub;
- Check Updates;
- a conditionally hidden Chat UI button;
- Terminal;
- Settings;
- Shutdown.

The only peer top-level view tabs are Models and Terminal at
`ui.html:4277-4282`. Most of the real application is hidden under secondary
log tabs at `ui.html:5313-5331`:

- llama.cpp;
- vLLM;
- Remote;
- Chat;
- Agent;
- Debug;
- Memory;
- Tools;
- Fleet;
- Patterns;
- conditional Gates.

This hierarchy mixes engine identity, application mode, orchestration,
telemetry, and administration. It should be replaced rather than extended.

The script `_tqLayoutInit` at `ui.html:6777-6810` also documents that the
original HTML closed `.log-area` prematurely and left Agent, Fleet, Gates,
Tools, Memory, and Patterns as direct-body orphans. JavaScript reparents those
nodes into the log container and then moves the container into Terminal. This
is a confirmed fragile compatibility workaround and a direct example of
implementation that must **not** be ported into AR. AR markup/component
ownership must be structurally correct without runtime DOM repair.

## Model Hub

The Model Hub is at `ui.html:4233-4271`.

### Controls and IDs

- `hub-search`: free-text model query;
- `hub-type`: All, GGUF, vLLM, GPTQ, or AWQ;
- `hub-sort`: downloads, likes, trending, or recent/last modified;
- Search action;
- Bonsai-family shortcut;
- `hub-url-input` and `hub-url-dl-btn`: direct repository/tree/file URL;
- `hub-results-filter`: client-side filtering;
- `hub-results`, `hub-detail`, and `hub-downloads` result/detail/job regions.

### Routes and expected response fields

- `GET /api/hub/search?q=&type=&sort=&limit=30` at `ui.html:28561` returns an
  array whose cards consume `id`, `tags`, `gated`, `downloads`, `likes`,
  `params`, `arch`, `ctx`, and `lastModified`;
- `GET /api/hub/info/<repo>` consumes repository metadata including `gguf`,
  `arch`, `params`, `ctx`, `pipeline_tag`, and tags;
- `GET /api/hub/files/<repo>` supplies downloadable file records;
- `GET /api/hub/readme/<repo>` supplies readme/detail content;
- nested file traversal appears around `ui.html:29071`;
- `GET /api/hub/downloads` returns an object keyed by download ID; each entry
  consumes `status`, `file`, `progress`, `last_log`, and `log`;
- accepted download states are `queued`, `downloading`, `error`, and
  `cancelled`, with successful terminal entries disappearing from the visible
  list;
- `POST /api/hub/download`, `/download-all`, `/download-url`, and `/cancel`
  implement job creation and cancellation around `ui.html:29229-29758`.

AR placement: `Models > Library / Hub`. Downloads should be represented by the
same shared job system used by engine installs, updates, creative downloads,
exports, and training.

## Loaded-model and instance navigation

`renderTabs()` at `ui.html:7855-7930` renders:

- one tab per active local instance;
- a permanent Remote launcher with route count;
- local close controls;
- a plus menu for llama.cpp, vLLM, and Remote API.

The running-model sidebar is at `ui.html:5297-5305`; route and managed-operation
cards are built around `ui.html:8383-8670`.

This is useful secondary navigation within Models. It must not become global AR
navigation.

## llama.cpp loader

Source: `ui.html:4291-4650`.

### User controls

- preset select, Save As, and Delete;
- responsibility: `auxiliary` or `qualified`;
- resource profile: custom, orchestrator 64K×1, orchestrator 32K×1, and worker
  pool presets including 2×32, 3×32 with admission checks, 4×16, and 8×16;
- Load, Unload, Reload, and status;
- model path;
- runtime build: auto, stock, Buun, Rotor, or Prism;
- optional multimodal projector path and enable toggle;
- GPU, GPU layers, port, and parallel slots;
- KV mode: symmetric, K-only, or custom;
- K and V cache type;
- total shared context and flash attention;
- threads, batch, temperature, top-p, top-k, and min-p;
- tensor split, Jinja, reasoning auto/off/on, thinking budget, tool-parser hint,
  and extra flags.

### Exact stored/load keys

The mappings at `ui.html:8032-8059` and `ui.html:12797-12817` use:

`responsibilityClass`, `resourceProfile`, `model`, `gpu`, `ngl`,
`runtime-build`, `port`, `np`, `mmproj`, `useMmproj`, `cache-k`, `cache-v`,
`cache-mode`, `tensor-split`, `ctx`, `fa`, `threads`, `batch`, `temp`, `topp`,
`top-k`, `min-p`, `extra`, `tool-parser`, `jinja`, `reasoning`, and
`reasoningBudget`.

Preserve these through a compatibility adapter even if AR uses normalized
camel-case domain names internally.

## vLLM loader

Source: `ui.html:4657-4893`.

### User controls

- Install vLLM + TurboQuant;
- presets;
- auxiliary/qualified responsibility;
- resource profile;
- Load, Unload, Reload, and status;
- model, GPU, and port;
- dtype, KV cache dtype, quantization;
- GPU-memory utilization, maximum model length, maximum sequences;
- eager mode, trust remote code, prefix cache;
- multimodal processor kwargs JSON;
- multimodal per-prompt limits JSON;
- tool-call parser and extra flags.

### Exact stored/load keys

The mappings around `ui.html:8110` and `ui.html:12846` use:

`responsibilityClass`, `resourceProfile`, `model`, `gpu`, `port`, `dtype`,
`cache-dtype`, `quant`, `gpu-mem`, `max-len`, `max-seqs`, `eager`, `trust`,
`prefix`, `extra`, `tool-parser`, `mm-processor-kwargs`, and
`limit-mm-per-prompt`.

vLLM remains optional. Its installation/update readiness belongs to AR's
optional-component manager, while these parameters belong to Models.

## Remote providers, native CLIs, and LM Studio

Source: `ui.html:4901-5281`.

### Route/provider controls

- presets;
- auxiliary/qualified responsibility;
- fast/quick route;
- stream-progress toggle;
- Load, Unload, Reload, and status;
- provider;
- base URL;
- allow-local-URL toggle;
- virtual bridge port in 9100-9199;
- maximum concurrency.

### Native agent runtime controls

At `ui.html:4976-5080`:

- import signed-in session, status, update, and logout;
- outer-managed versus native-team parallelism ownership;
- workspace-write versus read-only sandbox;
- network permission;
- reasoning effort;
- Codex service tier;
- context override;
- native subagent cap;
- TQ fleet-helper budget;
- fresh versus persistent session;
- maximum turns and timeout;
- Grok tool surface: lean, research, full, or media;
- candidate count, currently fixed to one;
- web, skills, self-check, and fleet toggles.

### Credential controls

At `ui.html:5089-5113`:

- saved credential selection;
- refresh and delete;
- nickname and secret;
- test;
- validate and save.

Credential administration must move to `Settings > Providers & Accounts`.
Chat/Models may select a saved credential reference, but must never own or
render its secret.

### Model controls

- model type: automatic, chat, or embedding;
- searchable model dropdown;
- model ID override;
- context override.

### LM Studio controls

At `ui.html:5165-5281`:

- load new versus attach;
- instance ID;
- GPU target, main GPU, split, and offload;
- context and sequences;
- eval and physical batch;
- K/V cache;
- TTL and seed;
- RoPE base and scale;
- MoE experts;
- unified KV, KV offload, flash attention, strict VRAM, keep memory, and mmap.

### Exact stored/load keys

The core mapping at `ui.html:8060-8110` and `ui.html:12819-12845` uses:

`responsibilityClass`, `fastRoute`, `streamProgress`, `provider`,
`credentialName`, `baseUrl`, `allowLocalUrl`, `modelType`, `remoteContext`,
`model`, `port`, and `maxConcurrent`, plus the native runtime and LM Studio
fields listed above.

Key routes include:

- `/api/remote/providers` at `ui.html:10303`;
- `/api/remote/credentials` behavior around `ui.html:10632`;
- `/api/remote/models` around `ui.html:10779`;
- credential test/delete around `ui.html:10891-10979`;
- `/api/remote/start` around `ui.html:11368`;
- runtime status/update/import/logout around `ui.html:10113-10291`;
- LM Studio hardware discovery around `ui.html:9946`.

## Shared model lifecycle and response contracts

Important shared routes and assumptions are:

- `GET /api/ports/used` at `ui.html:7021`;
- `GET /api/llama/status`, `/api/vllm/status`, and `/api/remote/status` around
  `ui.html:7287-7294`;
- `GET /api/gpus` around `ui.html:8877`, returning an array whose UI consumes
  `id`, `name`, `vram_used`, `vram_total`, and `temp`;
- engine prefixes `/api/llama`, `/api/vllm`, and `/api/remote` at
  `ui.html:9613-9615`;
- fleet list/presets/unload/cache routes around `ui.html:14533-14779`;
- doctor/recovery at `ui.html:11569-11678`;
- llama/vLLM update checks at `ui.html:29954-29955`;
- shutdown at `ui.html:30304-30306`.

Model start requests ultimately carry `service`, `cmd`, `distro`, and
`load_config`. Local status responses are treated as objects keyed by instance
ID, with an inner `status` used to promote `starting` to `running` or stop a
poller on terminal state.

The shared `api(method, path, body, options)` wrapper begins at
`ui.html:11471`. It:

- attaches cookie/native-ticket authentication;
- optionally applies an `AbortController` timeout;
- reads response text before parsing JSON;
- normalizes non-JSON failures;
- normalizes non-2xx responses to `ok: false`, `error`, and `_http_status`.

AR should retain this error-envelope discipline in its unified API client.

## Chat and Canvas

There are two complete visual Chat surfaces:

- embedded Chat at `ui.html:5361-5654`;
- fullscreen overlay at `ui.html:5992-6378`.

Static markup contains 224 `chat-*` IDs, of which 140 are `chat-ui-*` overlay
IDs. There are 83 exact panel/overlay suffix pairs, including message list,
input, profile, route, reasoning, Canvas, sessions, workspace, memory, tools,
activity rail, peer panel, and event-tail controls. These are two DOM views of
one state object, not two independent workspaces.

### Main Chat controls

- system prompt;
- Sessions;
- Tools;
- Connections in fullscreen;
- latest artifact;
- open URL;
- fleet mode;
- reply limit;
- clear conversation;
- profile;
- Agent versus Direct mode;
- next-turn model route;
- model reasoning effort;
- TQ reasoning policy: auto, direct, low, medium, high, or maximum.

### Agent request variables

The `/api/agent/chat` body is assembled around `ui.html:19910-20240` and may
contain:

- `message`;
- `session_id`;
- `operation_id`;
- numeric `port` when not auto/profile-routed;
- `profile_name`;
- `tq_reasoning_level`;
- optional `max_tokens`;
- optional `reasoning_effort`;
- `mode: "orchestrator"`;
- `images`.

Direct requests use `/<engine>/proxy/<port>/v1/chat/completions` and send a
standard model/messages/max-token/stream body with provider-specific reasoning
and metadata.

### Canvas controls and capabilities

The embedded Canvas begins at `ui.html:5389`; its overlay counterpart begins
around `ui.html:6130`.

Controls include:

- resizable width;
- URL entry;
- reload;
- open externally;
- version history;
- close;
- Preview, Source, and Details;
- revision selection;
- change request input;
- busy/loading state;
- live-browser state.

Artifact and browser behavior around `ui.html:26277-27498` supports:

- HTML/app rendering and rewrite;
- Markdown;
- JSON/JSONL;
- CSV/TSV;
- notebooks;
- images, audio, and video;
- spreadsheets;
- archives;
- documents and slides;
- source and detail inspection.

Artifact requests attach `operation_id` when available, otherwise
`session_id`. `docs/canvas.md:61-109` explicitly says Canvas belongs to the
active chat/profile boundary and clears when that boundary changes.

AR should preserve all Canvas behavior through one responsive component. Do
not port both DOM trees or their manual synchronization code.

## Critical CEO and sub-orchestrator workspace finding

The single `const Chat` object begins at `ui.html:16977`. It owns one:

- `messages` array;
- `profileName`;
- `_agentSessionId`;
- `managedOperationId` and `managedOperation`;
- Canvas path/history/notes/evidence set;
- activity rail;
- peer set;
- selected tools/connections state.

`_persistChatState()` at `ui.html:23981-24066` stores one profile, one session,
one direct-session boundary, one Canvas boundary, and one event tail in the
single localStorage key `tq_chat_state_v1`.

`setProfile()` at `ui.html:24374` warns and then calls `clearHistory()`. That
clears transcript, active session, peer/activity state, and Canvas. Agent/Direct
mode switching likewise starts a fresh boundary around `ui.html:24080`.

Consequences:

- selecting another orchestrator/profile is not switching among retained
  workspaces;
- only one operation is visibly attached at a time;
- child agents appear as peer/activity rows, not as independently persistent
  workspaces;
- saved backend sessions can be reloaded, but the visible live state is still
  singleton and destructive on profile change.

### Required AR workspace model

Implement an `OrchestratorWorkspaceRegistry` keyed by:

- `orchestrator_id`;
- `session_id`;
- optional `operation_id`.

Each workspace record should own:

- transcript and stream state;
- Canvas path, revisions, and artifacts;
- process/activity events;
- peer/worker/reviewer view;
- workspace and branch identity;
- route/profile selection;
- managed-operation status;
- tool and connection capability view;
- memory scope/provenance;
- pending approvals;
- durable state and last activity.

The Master CEO needs both its own ordinary workspace and a portfolio/control
plane over all subordinate work. Durable user-facing sub-orchestrators need
independently switchable workspaces. Transient workers and reviewers should
normally remain children of their owning orchestrator and become standalone
workspace choices only when explicitly promoted.

Do not make every orchestrator a global application tab. Put the selector and
status list inside Chat and Work.

## Sessions, history, workspaces, memory, and control plane

The Sessions drawer begins at `ui.html:5425`; the overlay duplicate begins at
`ui.html:6169`. Its secondary views are:

- Chats;
- History;
- Memory;
- Control.

Controls include:

- live-chat filter;
- durable graph search;
- Fresh and Sterile session creation;
- lineage, events, and children;
- workspace checkpoints and promotion;
- memory scope/load/search/review;
- control target session/operation;
- directive and steer.

Routes are grouped at:

- `/api/agent/session-graph/*`, `ui.html:22620-22779`;
- `/api/agent/hindsight/*`, `ui.html:22823-23015`;
- `/api/agent/workspaces/*`, `ui.html:23038-23167`;
- `/api/agent/control-plane`, `ui.html:23182-23226`;
- live/saved history/delete, `ui.html:23719-23878`;
- read-only workspace status/search/describe,
  `ui.html:17330-17585`.

`docs/session_workspace_and_memory_graph_architecture.md:235-256` describes a
future main agent as a metadata/control-plane coordinator rather than another
competing orchestrator. It calls for visibility into running, paused, blocked,
and complete sessions; workspace/branch; child agents; outstanding tools; and
review status. Lines 380-397 call for explicit Continue, Fresh, Sterile, Fork
conversation, Fork experiment, and memory-provenance behavior.

That planning is the best conceptual match for AR's Master CEO portfolio view.

## Managed operations

Creation begins around `ui.html:18777-18828`. The current UI asks for
objective, title, and workspace through `window.prompt`, then sends a selected
orchestrator route, defaulting to `orchestrator`, with:

- `session_id`;
- `supervisor_routing.profile_name`;
- `supervisor_routing.port`;
- `supervisor_routing.max_tokens`;
- `supervisor_routing.reasoning_effort`;
- `supervisor_routing.allowed_ports`;
- `supervisor_routing.fallback_ports`.

Controls at `ui.html:5556-5568` and `ui.html:6116-6128` include:

- Plan;
- Start;
- Begin review;
- Steer;
- Limits;
- Routes;
- Renew budget;
- Promote idea;
- Retry blocked;
- Pause;
- Resume;
- Stop;
- Detach.

`docs/managed_operations.md:50-57` confirms that an operation pins its owning
session and selected orchestrator endpoint/profile.

AR placement: `Work`, with a proper form or drawer instead of prompts, a CEO
portfolio, filters, budget/routes/review/approval panels, and deep links to the
owning orchestrator workspace.

## Profiles and agent controls

The Agent panel at `ui.html:5607-5654` exposes tools, sessions, embedding
source, agent configuration, active profile, edit/new actions, and an
AI-assisted profile builder.

The profile editor at `ui.html:6389-6579` includes:

- name, version, and description;
- maximum steps, temperature, tool-filter top-k, context tail, and tool format;
- smart filter, `is_orchestrator`, maximum concurrency, and total budget;
- model, context, capabilities, fallback models, tool floor, disallowed tools,
  exact tools, auto route, and lazy tools;
- memory scope and inherited blocks;
- tool categories;
- default permission mode, allow, ask, and deny;
- logging, destructive guard, HITL, learning, shadow critic, and timeout
  middleware;
- Markdown body and advanced JSON;
- delete, Save As, cancel, and save.

The AI builder at `ui.html:6584-6614` accepts a description, name hint, and
model port.

The UI intentionally hides internal subagent profiles unless a preference is
enabled. AR should preserve that restraint.

Important domain distinction for AR:

- a **profile** is reusable policy/configuration;
- an **orchestrator** is a durable identity/workspace that uses a profile.

Changing a profile must not destroy or replace a workspace.

## Tools, connections, activity, and routes

Tools drawers begin at `ui.html:5506` and `ui.html:6250`. They consume
`/api/agent/tools` and `/api/agent/profiles/<name>` around
`ui.html:23639-23640` to show visible and routed tool manifests.

The Connections drawer at `ui.html:6262-6308` covers:

- GitHub CLI import;
- GitHub, Gmail, Outlook, Discord, Telegram, and X;
- tenant, client ID, client secret, callback, bot token, and write scopes;
- OAuth/token actions.

Routes are `/api/connectors/status`, `/api/connectors/action`, and connector
flow behavior around `ui.html:23361-23602`.

Connection administration belongs in `Settings > Providers & Accounts`.
Contextual Chat/Work drawers should show only capability, authority, selected
account reference, and connection health.

Activity rails at `ui.html:5519` and `ui.html:6313` expose:

- step;
- session;
- profile;
- port;
- middleware;
- routing inspector;
- reasoning allocation;
- peers;
- per-turn and cumulative tokens;
- elapsed time;
- peer panel and event tail.

These should become each orchestrator workspace's Process/Agents/Trace views.

## Fleet

Source: `ui.html:5655-5693`.

Controls:

- clear cache on unload;
- clear cache now;
- refresh;
- active endpoint filter;
- preset load, delete, and save.

Routes include `/api/fleet/list`, `/api/fleet/presets`, `/api/fleet/unload`,
`/api/fleet/clear_cache`, and `/api/fleet/load_preset` around
`ui.html:14533-14805`.

AR split:

- Loaded instances and lifecycle: `Models > Loaded`;
- routes/fallbacks: `Models > Routes`;
- admission/resource plans: `Models > Capacity`;
- health, utilization, queues, failures: `Operations > Observe`.

## Patterns and advanced harness features

Source: `ui.html:5697-5877`.

Multi-agent methods:

- debate;
- committee;
- blackboard;
- Tree of Thoughts;
- lead-team;
- triad;
- dual-system;
- self-improve;
- Skill Forge.

Other controls:

- prompt, rounds, stances, run, and clear;
- LoRA list/activate/A-B;
- PRM select/activate;
- skill search/status/reindex and executable recipes;
- benchmark suite/run;
- browser HAR and traces;
- web-adapter derive/review/status;
- slash-command list/run.

The route families occur around `ui.html:15049-15718`.

Disposition: preserve capabilities, but redistribute them among contextual
orchestrator Methods, Skills, Evaluate, Training, and Advanced/Diagnostics.
Retire the single crowded Patterns tab.

## Gates, Tools, and Memory

Gates at `ui.html:5880` are conditional pending-human-action controls. They
belong in `Operations > Inbox / Approvals`, with badges and links from the
owning operation and orchestrator.

The Tools dashboard at `ui.html:5893-5919` reports tool call count and latency.
It belongs in `Operations > Observe`.

Memory at `ui.html:5921-5988` exposes:

- profile picker;
- Blocks, Knowledge, and Episodes;
- content, category, confidence, valid-from and valid-to;
- add, filter, and load-older actions.

Memory API behavior is around `ui.html:15970-16298`.

AR should provide:

- contextual Memory per orchestrator;
- cross-system context observation in Operations;
- memory policy, storage, and retention in Settings;
- visible provenance, scope, trust/confidence, age, expiry, and inheritance.

## Terminal and Debug

The raw terminal input and `POST /api/exec` are at `ui.html:6619-6624` and
`ui.html:16928`. Debug filters at `ui.html:5342-5357` include API, service,
state, GPU, Chat, Hub, browser, update, poll, init, error, and free text.

Preserve these for advanced diagnostics. They should not be primary navigation
or a first-run surface.

## Settings

The modal shell starts at `ui.html:6635`. Generated tabs are defined at
`ui.html:31504-31558`:

- Preferences;
- Quality;
- Tools;
- Help.

### Preferences

At `ui.html:31595-31629`:

- default chat profile;
- default GPU;
- console debug logs;
- show internal/subagent profiles;
- show test/fixture tools.

### Quality

At `ui.html:31635-31720`:

- kill-switch inventory;
- environment label and description;
- state;
- operator override.

Routes: `GET /api/agent/kill_switches` and
`POST /api/agent/kill_switches/set`.

### Tools

At `ui.html:31738-32330`:

- tool performance;
- TurboQuant capacity planner with base model, quantization, desired agents,
  and desired context sent to `/api/tq/plan`;
- RAG GC preview/sweep;
- HAR and browser codegen;
- worktrees;
- LoRA, Skill Forge, PRM, and benchmark catalogs.

### Help

At `ui.html:32352-32420`:

- docs catalog via `/api/system/docs`;
- document retrieval via `/api/system/docs/get`;
- API surface inventory.

### Unified AR Settings placement

- General: Welcome visibility, default start area, theme, density, motion,
  accessibility;
- Agents & Orchestration: CEO/default orchestrator, profiles, internal-role
  visibility, operation defaults and limits;
- Models & Compute: default GPU, engine defaults, optional installations,
  cache and resource presets;
- Providers & Accounts: credentials, native CLI sessions, connectors;
- Quality & Safety: kill switches, permissions, middleware, approvals;
- Memory & Context;
- Creative;
- Video;
- Storage & Retention;
- Updates;
- Diagnostics & Advanced.

Move tool performance and maintenance out of Settings into Operations. Move
capacity planning into Models. Move LoRA, PRM, skills, and benchmarks to their
owning model/training/evaluation surfaces. Move docs to Welcome/Help.

## API surface census

Static text contains:

- 69 direct `fetch(...)` sites;
- 158 textual `api(...)` occurrences, including the wrapper definition and
  dynamically templated call paths;
- 69 distinct exact quoted `/api/...` route roots detected by a conservative
  literal scan, plus numerous templated subroutes;
- 3 EventSource constructors;
- 18 `setInterval` sites;
- 6 AbortController constructions;
- 3 streaming reader acquisitions.

Important route families include:

- system: live, health, doctor, preflight, recovery, docs, shutdown;
- engines: llama, vLLM, remote, status, logs, streams, setup, updates;
- models: ports, GPUs, presets, Hub, downloads;
- fleet: list, status, load, unload, presets, cache;
- agent: chat, profiles, tools, sessions, session graph, workspaces, hindsight,
  memory, gates, control plane, feedback, embeddings;
- harness extensions: patterns, LoRA, PRM, skills, benchmark, browser,
  adapters, slash commands, RAG GC, worktrees;
- connectors;
- native runtime and credentials.

The three SSE paths are:

- model metadata progress at `ui.html:13050-13056`;
- per-instance engine log stream at `ui.html:13420-13429`;
- bridge UI events at `/api/events/stream?since=...`, initialized around
  `ui.html:24675-24710`.

AR should preserve remote API flexibility while presenting all internal calls
through one versioned gateway and typed client. Direct function invocation
inside AR services and remote access are complementary; the UI should not need
to know which internal service boundary executed the work.

## Progress, spinner, cancellation, and status patterns

TQ has several useful patterns that should be normalized in AR:

- update modal with progress label, bar, fill, and log at
  `ui.html:4208-4229`;
- `withButtonBusy` wrappers for Hub, Fleet, and maintenance actions;
- engine Load/Unload/Reload buttons and status dots;
- queued/downloading/error/cancelled download rows and cancel buttons;
- download polling at two-second cadence that stops after three idle ticks at
  `ui.html:29574-29590`;
- individual and batch-download safety timeouts capped at four hours;
- vLLM installation progress polling at three or ten seconds only while the
  vLLM panel is active;
- Canvas busy overlay and live-browser state;
- Chat streaming cursor with AbortController cancellation;
- activity rail, peer status, event tail, and managed-operation lifecycle;
- conditional approval/gate state;
- system recovery and bridge online/reconnecting/offline state.

AR should replace these independent local mechanisms with one shared job
record shape, for example:

- stable `job_id` and owner;
- operation type and exact target;
- `queued | running | blocked | awaiting_approval | cancelling | cancelled |
  succeeded | failed`;
- phase, progress numerator/denominator, rate, ETA, and bounded log tail;
- created/started/updated/finished timestamps;
- cancellable/retryable flags;
- structured failure and recovery action;
- related orchestrator, session, operation, model, artifact, or project IDs.

## Shadow dashboard planning source

`isolated_side_work/tq_dashboard_control_panel_ideas.md:1-60` proposes ten
cross-cutting dashboard ideas. Lines 63-69 require read-only defaults, exact
targets, diff/impact preview, confirmation, audit, and rollback. Lines 78-100
group the work into Model Meter, Incident/Provider Reliability, Context &
Memory, Evaluation, Governance, and Training. Lines 102-190 describe a shared
operations shell and normalized gateway.

Do not ship the six projects as six independent bundled applications. Each has
its own copied Next/Vite/npm scaffold and lockfile. Port selected components,
schemas, and visual ideas into AR's one UI dependency tree.

Recommended single Operations hierarchy:

- Overview / Inbox;
- Observe:
  - Model Meter,
  - Context;
- Route & Capacity;
- Evaluate;
- Training;
- Incidents;
- Govern;
- Trace / Search;
- Sources / Adapter Health;
- Diagnostics / Maintenance.

## Model Meter shadow

Source:
`isolated_side_work/model_meter_dashboard`.

Navigation at `app/dashboard-state.ts:5`:

- Overview;
- Models;
- Routing;
- Capacity;
- Agents;
- Failures;
- Sources.

`app/page.tsx` contains 10 literal JSX control sites: 7 buttons, 1 input, and
2 selects. It provides:

- 24h, 7d, and 30d ranges;
- reload snapshot;
- model search/select;
- route select and hypothetical-condition preview;
- workload/capacity forecast;
- agent receipts;
- failures and source health.

`app/dashboard-data.ts:1-130` defines provider, route, calls, input/output/cache,
priced cost, status/trend, routing/fallback, queue, TTFT, throughput, context,
headroom, agents, failures, receipts, and source health.

The page reads `/dashboard-snapshot.local.json` and falls back to representative
data around `app/page.tsx:61`. Its one-shot collector is described in
`README.md:28-50`; it reads the history database read-only and the budget
ledger, then writes a bounded local snapshot. `SCOPE.md:26-115` identifies
candidate live sources and normalized routing/capacity records.

Disposition: preserve under `Operations > Observe`, but label every metric as
observed, estimated, stale, unavailable, or simulated. Routing and Capacity are
secondary views, not competing global Models tabs.

## Context & Memory Observatory shadow

Source:
`isolated_side_work/context_memory_observatory`.

`README.md:1-18` explicitly says it is fixture-only and disconnected.

Navigation at `app/observatory-state.ts:3`:

- Overview;
- Sessions;
- Memory;
- Lifecycle;
- Recall;
- Sources.

`app/page.tsx` contains 10 literal JSX control sites: 8 buttons, 1 input, and
1 select. Controls cover health filter, session selection, context-pressure
scenario, memory state/query, and lifecycle type.

`app/observatory-data.ts:5-83` models session/agent/profile/model, native versus
estimated context, usable/total/peak context, memory source, claim metadata,
trust/confidence, age/expiry/recall, lifecycle transitions, and truncation.

Disposition: `Operations > Observe > Context`; every session must deep-link to
the matching orchestrator workspace.

## Evaluation & Regression Lab shadow

Source:
`isolated_side_work/evaluation_regression_lab`.

`README.md:3-18` states that it is fixture-only and disconnected.

Navigation at `app/lab-state.ts:3`:

- Overview;
- Runs;
- Compare;
- Regressions;
- Suites;
- Readiness;
- Sources.

`app/page.tsx` contains 13 literal JSX control sites: 10 buttons, 1 input, and
2 selects. It provides run/candidate/regression filters, staged suite,
candidate, task limit, local plan preview, and readiness choice.

`app/lab-data.ts:6-89` models suite, candidate, route, status, cases, pass rate,
score, latency, tool success, cost, failures, scorers, regressions, and
readiness gates.

Disposition: `Operations > Evaluate`, with deep links from Models and Work.
Live benchmark execution requires preflight, authority, job state, and audit;
the current preview must not be presented as an executed run.

## Incident Command Center shadow

Source:
`isolated_side_work/incident_command_center`.

Navigation at `app/incident-state.ts:3`:

- Command;
- Incidents;
- Timeline;
- Systems;
- Providers;
- Rehearsal;
- Sources.

`app/page.tsx` contains 13 literal JSX control sites: 8 buttons, 2 inputs,
2 selects, and 1 textarea. It provides severity and timeline filters,
provider/system matrices, and local rehearsals for drain route, pause new work,
or increase fallback weight with exact target, reason, preview,
acknowledgement, apply, and rollback.

`app/incident-data.ts:1-109` models incident severity/status/timeline/blast
radius, systems, alerts, provider reliability, safe credential signals,
catalog changes, and source health. `README.md:10-24` states it is
representative and disconnected.

Disposition: `Operations > Incidents`. Provider health may link to account
settings, but no secret belongs in this surface.

## Operations Governance Console shadow

Source:
`isolated_side_work/operations_governance_console`.

Navigation at `app/governance-state.ts:3`:

- Command;
- Tools;
- Approvals;
- Changes;
- Drift;
- Data;
- Retention;
- Audit;
- Sources.

`app/page.tsx` contains 12 literal JSX control sites: 7 buttons, 3 inputs,
1 select, and 1 textarea. It provides tool/policy filters, approval decisions,
reason/acknowledgement/preview, rollback rehearsals, drift filtering, data and
retention proposals, audit domains, and sources.

`app/governance-data.ts:1-50` models authority, scope, policy, exact approval
target, policy/argument hashes, expiry, violations, config fingerprints,
rollback, drift, redaction, retention, exposure, and audit evidence.
`README.md:3-11` states that actions record only local page state.

Disposition: `Operations > Govern`; pending approvals also appear in global
Inbox and the owning operation/workspace. Mutations require exact-target
preview, reason, acknowledgement, audit receipt, and rollback where possible.

## Model Training shadow

Source:
`isolated_side_work/model_training_dashboard`.

Navigation defined through `app/training-data.ts` and `app/training-state.ts`:

- Overview;
- Datasets;
- Recipes;
- Runs;
- Checkpoints;
- Evaluation;
- Export;
- Lineage;
- Sources.

`app/page.tsx` contains 16 literal JSX control sites: 13 buttons, 1 input, and
2 selects. It provides dataset/recipe/run/checkpoint selection, hardware
scenario preflight, start/resume plan previews, run filtering, export format,
and importance-matrix preview.

The typed model covers dataset versions/fingerprints/filters/splits/tokens,
SFT/DPO/LoRA recipes, base revision, optimizer/batch/storage/hardware, run
telemetry, checkpoints/resumability, gates, artifacts, failures, and sources.

`README.md:10-19` explicitly says it calls no TQ, GPU, trainer, filesystem, or
action endpoint.

Disposition: optional `Operations > Training`. Show it only when a supported
trainer capability is installed. Evaluation links to Evaluate; exports link to
the Models library and artifact system.

## Incomplete-looking stubs and compatibility artifacts

### Confirmed incomplete or disconnected UI

1. `pages/dashboard.html` is a generic “Site Dashboard” placeholder. It links
   nonexistent `../styles/base.css` and `../scripts/app.js`.
2. `pages/settings.html` is a generic “Site Settings” placeholder with the
   same nonexistent assets.
3. Context, Evaluation, Incident, Governance, and Training shadow dashboards
   are deterministic fixture/rehearsal UIs without live adapters.
4. Model Meter has a one-shot local snapshot collector, not a live gateway.
5. Shadow control actions are local previews/reducer transitions unless their
   README explicitly says otherwise.

### Incomplete interaction quality, but useful behavior

- managed-operation creation/configuration uses `window.prompt` rather than a
  validated form;
- the hidden Chat header button is readiness-gated and is not itself evidence
  of missing implementation;
- native-runtime candidate count is fixed at one and should remain a declared
  constraint rather than a misleading selector;
- the main UI has no independent per-orchestrator workspace switcher despite
  backend session/operation primitives.

### Not incomplete stubs

The `stub` comments around `ui.html:7262-7586` refer to transient bootstrap
model-instance records that are promoted/reconciled with bridge state. They
are not user-facing placeholder features and should not be removed merely
because they use the word “stub.” Their behavior should be replaced by a
typed hydration/reconciliation process in AR.

## Performance and memory risks

### Duplicate Chat DOM

TQ updates two nearly complete Chat trees. The 83 exact suffix-paired control
sets create duplicate DOM, duplicate paint/layout work, and extensive manual
two-way synchronization. AR must render one Chat/Canvas component tree and
allow it to resize, route, or detach without creating a second state owner.

### Keyed workspace growth

Moving from one singleton to multiple orchestrator workspaces can create a new
memory problem if every inactive workspace retains full transcripts, Canvas
documents, peer events, tool payloads, and browser frames in memory.

Use bounded keyed stores:

- keep full reactive state only for active/recent workspaces;
- retain metadata and durable IDs for inactive workspaces;
- page transcript/history from backend storage;
- virtualize long lists;
- retain bounded event/log tails;
- release browser frames, object URLs, previews, and large artifact bodies on
  workspace deactivation;
- never duplicate one workspace's data for docked and detached views.

Useful donor bounds to preserve or improve include:

- Chat messages capped at 200 around `ui.html:18564`, `19888`, and `20053`;
- Direct-message localStorage capped at 200 messages and 256 KiB around
  `ui.html:23987-24020`;
- UI event persistence capped at 50 rows at `ui.html:24062`;
- Canvas history merged to the most recent 20 entries around
  `ui.html:26088`;
- peer steps capped at 150 per peer around `ui.html:27839`;
- debug output capped at 2,000 DOM lines at `ui.html:6834-6885`.

### Polling and connection budget

The donor contains 18 interval sites. Several are responsibly guarded by
document visibility, in-flight flags, SSE preference, idle backoff, or
terminal-state cleanup. Important examples:

- per-instance log SSE with one-second polling fallback at
  `ui.html:13420-13567`;
- Gates polling every ten seconds at `ui.html:14920-14928`;
- active managed-operation refresh every five seconds and idle/blocked refresh
  no more often than sixty seconds at `ui.html:28191-28215`;
- Chat persistence every ten seconds at `ui.html:28218-28220`;
- fleet fallback reconciliation every five seconds with SSE/remote-only
  deferral at `ui.html:28221-28255`;
- GPU polling every thirty seconds and paused when hidden at
  `ui.html:28320-28370`;
- Hub download polling every two seconds only while active;
- bridge/recovery/status-bar timers at `ui.html:32870-32884`.

AR must not create one copy of these pollers per mounted dashboard or
orchestrator workspace. Use one subscription/poll coordinator per resource,
deduplicate in-flight reads, pause hidden/nonessential work, prefer the shared
event stream, and fan normalized state out to consumers.

### Shared job state

Downloads, installs, model lifecycle, updates, training, evaluation, export,
and creative tasks must consume one background-job store. Without that,
multiple dashboards will independently poll the same work, disagree about
terminal state, retain separate logs, and multiply memory/network load.

### Shadow-dashboard dependency bloat

Each shadow project currently carries its own framework scaffold and
`package-lock.json`. They are design donors, not six runtime packages. Port
their selected schemas/components into AR's existing UI dependency graph and
delete no donor source during this migration audit.

## Recommended AR top-level information architecture

A calm top-level shell can remain:

1. Intro / Getting Started;
2. Home;
3. Chat;
4. Work;
5. Create;
6. Projects / Media;
7. Models;
8. Operations;
9. API;
10. Settings.

The Intro tab should appear for first run, be closable, and be restorable with
`Settings > General > Show Getting Started`.

### Chat contextual navigation

- CEO/sub-orchestrator selector;
- Conversation;
- Canvas;
- Process;
- Agents;
- Tools;
- Memory;
- Artifacts;
- Trace.

### Work contextual navigation

- Portfolio;
- Operations;
- Sessions;
- Plans;
- Reviews;
- Approvals;
- Deliverables.

### Models secondary navigation

- Library / Hub;
- Install;
- Configure / Load;
- Loaded;
- Routes;
- Capacity;
- Evaluation links.

### Operations secondary navigation

- Overview / Inbox;
- Observe;
- Route & Capacity;
- Evaluate;
- Training, optional;
- Incidents;
- Govern;
- Trace / Search;
- Sources / Adapter Health;
- Diagnostics / Maintenance.

## Migration rules and acceptance criteria

1. Do not copy `ui.html` as the AR shell.
2. Do not port the runtime DOM-reparenting workaround.
3. Do not port both Chat DOM trees.
4. Preserve every loader parameter through typed schemas and adapters.
5. Separate credentials/accounts from model load forms.
6. Separate reusable profiles from durable orchestrator workspaces.
7. Key Chat, Canvas, process, memory, and operation state by workspace.
8. Give the CEO a portfolio/control-plane view and its own workspace.
9. Keep transient workers beneath their owning orchestrator unless promoted.
10. Use one shared job/progress/cancel store.
11. Use one subscription/poll coordinator per backend resource.
12. Keep Terminal, raw JSON, internal profiles, fixture tools, and destructive
    controls advanced or permission-gated.
13. Surface exact target, impact, approval, audit, and rollback for mutations.
14. Mark data provenance: observed, estimated, stale, simulated, fixture, or
    unavailable.
15. Integrate shadow dashboards as Operations views, not independent apps.
16. Retire the broken `pages/` placeholders.
17. Preserve remote API access while allowing direct internal service calls.
18. Qualify every migrated selector against its request key and response
    field before declaring UI parity.

## Uncertainties and nonclaims

- No browser or runtime test was performed.
- No API response was observed.
- Static route presence does not prove the current handler works.
- Static selector matching does not prove event ordering or dynamic lifecycle
  correctness.
- The 69 literal route-root count excludes paths assembled from variables and
  template expressions.
- JSX control counts are literal source sites, not final rendered element
  counts after mapped collections.
- Shadow dashboards are not live merely because they have polished controls
  and tests.
- Model Meter's snapshot collector is not a live dashboard adapter.
- AR's current unified endpoint names still need a direct contract mapping to
  these TQ donor routes.
- GPU/model/runtime behavior was intentionally not tested.
