# UI pages

Source of the labels and promises: `NAVIGATION` in `src/agent_rocko/ui/app.js` (Tester release, identical to the main tree on 2026-10-20). Source of who paints the page: `MOUNTED_WORKSPACE_RENDERERS` in the same file, starting near line 10213.

Routes are `#/<section>/<tab>`. The default tab is the first one in each section.

There are 57 mounted tabs. Write one [PAGE-BRIEF.md](PAGE-BRIEF.md) section for each row. The "Promise" column is the navigation description, shortened. The renderer can be more specific, and the brief follows the renderer.

## Start

### Welcome — one tab — `#/welcome/start`

Get connected and start the first task. Renderer: `welcome-workspace.js` · `createWelcomeWorkspaceRenderer`.

| Tab | Route | Promise | Also read |
| --- | --- | --- | --- |
| Start Here | `#/welcome/start` | Product state, optional capabilities, a provider or local model, then Rocko | `first-connection.js`, `setup-options.js`, `setup-hardware.js`, `setup-chat-bridge.js` |

### Home — one tab — `#/home/overview`

| Tab | Route | Promise | Renderer |
| --- | --- | --- | --- |
| Overview | `#/home/overview` | Product state, then jumps to chat, models, active work, or operations | `app.js` · `renderHome` |

### Chat — eight tabs — `#/chat/conversation`

Talk with the selected orchestrator and follow its work. The eight tabs share one selected capsule.

| Tab | Route | Promise | Renderer | Also read |
| --- | --- | --- | --- | --- |
| Chat | `#/chat/conversation` | Separate transcripts, streams, pauses, and results for Master Rocko and each sub-orchestrator | `app.js` · `renderConversationFoundation`, `mountConversationHandle`, `orchestratorSelector` | `conversation-client.js`, `chat-markdown.js`, `chat-artifact-actions.js`, `chat-canvas.js`, `saved-chat-activity.js`. The shell says "Opening conversation…" until the handle mounts |
| Canvas | `#/chat/canvas` | Layout, revisions, and artifact references for this orchestrator | `canvas-workspace.js` · `createCanvasWorkspaceRenderer` | `canvas-client.js`, `canvas-browser-tools.js`, `workspace-registry.js` |
| Process | `#/chat/process` | Operations, routes, limits, blockers, and next actions for this capsule | `orchestrator-workspaces.js` · `process` | `governance-workspaces.js` (`buildProcessGovernanceControls`) |
| Team | `#/chat/team` | Workers, delegated leaders, mailboxes, assignments, review | `orchestrator-workspaces.js` · `team` | `buildTeamGovernanceControls` |
| Context | `#/chat/context` | Context pressure, history, inherited sources, provenance | `orchestrator-workspaces.js` · `context` | `capsule-memory-panel.js` |
| Artifacts | `#/chat/artifacts` | This orchestrator's artifacts, linked to operations, Media, and projects | `orchestrator-workspaces.js` · `artifacts` | `artifact-client.js` |
| Evidence | `#/chat/evidence` | Checks, failures, decisions, receipts, checkpoints, verification | `orchestrator-workspaces.js` · `evidence` | `execution-history-panel.js` |
| Manage | `#/chat/manage` | Resources, permissions, tools, recovery. Unavailable writes stay disabled | `orchestrator-workspaces.js` · `manage` | `buildManageGovernanceControls`, `agent-profile-panel.js`, `execution-grant-panel.js`, `workspace-task-permissions.js`, `skill-candidate-panel.js`, `workspace-checkpoints.js` |

### Work — six tabs — `#/work/active`

Portfolio execution: operations, orchestrators, workers, reviewers, schedules.

| Tab | Route | Promise | Renderer | Also read |
| --- | --- | --- | --- | --- |
| Active | `#/work/active` | Paged operations, lifecycle detail, owner-checked cancel | `app.js` · `renderWorkActive`, `renderWorkActiveSnapshot`, `renderOperationDetailPanel` | `operations-client.js`, `operations-view-model.js`. Cancel review labels: "Review cancel", "Cancel reviewed operation" |
| Orchestrators | `#/work/orchestrators` | Read-only ownership tree of the master and loaded sub-orchestrators | `app.js` · `renderWorkOrchestrators` | `orchestrator-client.js` |
| Workers & Review | `#/work/workers` | Private workers, assignments, review evidence, no listener addresses | `work-operations-workspaces.js` · `workers` | `workflow-directory-panel.js` |
| Schedules | `#/work/schedules` | Recurring goals, owners, dependencies, next dispatch | `work-operations-workspaces.js` · `schedules` | `orchestration-workflow-panel.js` |
| Inbox | `#/work/inbox` | Typed mailbox for the selected orchestrator, newest page first | `app.js` · `renderWorkInbox` | |
| History | `#/work/history` | Permission-scoped search across the portfolio, then the recorded stream | `work-operations-workspaces.js` · `history` | `execution-history-panel.js` |

## Create

### Create — seven tabs — `#/create/studio`

Speech, text, image, video, music, audio finish, and Comfy, grouped by outcome.

| Tab | Route | Promise | Renderer | Also read |
| --- | --- | --- | --- | --- |
| Studio | `#/create/studio` | Outcome-first entry into a qualified engine, plus recent outputs | `app.js` · `renderCreateStudio` | `creator-production-panel.js` |
| Speech | `#/create/speech` | One speech studio for every qualified voice engine, including long form and transcription | `creative-workspaces.js` · `speech` | `tts-client.js`, `tts-voice-batch.js`, `tts-whisper-panel.js`, `tts-worker-panel.js` |
| Image & Video | `#/create/visual` | Omni visual engines by operation schema, readiness, preflight, execution, output | `creative-workspaces.js` · `visual` | `omni-client.js`, `hosted-media-panel.js` |
| Music & Audio | `#/create/audio` | One route, four local tabs: AI Engines (Omni audio family), Soundtrack Composer (audiogen via `vme.audio`), Beat Analysis, Project Transcription | `creative-workspaces.js` · `createAudioSuiteRenderer` | `omni-client.js`, `vme-creator-workspaces.js`, `vme_audio_generation.py`. Wiring in [WRITER-FACTS.md](WRITER-FACTS.md). Harvest in `controls/04-create.md` |
| Specialist Text | `#/create/text` | AnyGPT text-chat. Audio, image, and video inputs stay unavailable | `creative-workspaces.js` · `text` | `omni-client.js` |
| Audio Edit & Finish | `#/create/finish` | Waveform edits and finishing chains on immutable artifacts | `finish-workspace.js` · `createFinishWorkspaceRenderer` plus `createFinishEditor`, `createAudioEditor`, `createTypedTransforms`, `createExpertTransforms`, `createCompositionEditor` | `media-process-client.js`, `src/tts_audio_core/`. Labels in `controls/04-create.md` |
| Workflows | `#/create/workflows` | Comfy graphs, requirements, queue, history, outputs | `creative-workspaces.js` · `workflows` | the `comfy-*.js` panels and `workflow-recovery-controls.js` |

### Media — three tabs — `#/media/library`

One library and player for media made anywhere in Rocko.

| Tab | Route | Promise | Renderer | Also read |
| --- | --- | --- | --- | --- |
| Library | `#/media/library` | Grid or list, search, filters, collections, stable artifact identity. Also mounts host storage, the artifact budget, and the speech cache | `app.js` · `renderMediaLibrary` | `media-library-controls.js`, `media-library-view-model.js`, `artifact-client.js`, `host-storage-panel.js` |
| Player | `#/media/player` | Image, audio, video, waveform, captions, technical metadata | `app.js` · `renderMediaPlayer` | |
| Lineage | `#/media/lineage` | Exact parents and producer, operation, job, and provenance | `app.js` · `renderMediaLineage` | |

### Projects — three tabs — `#/projects/all`

| Tab | Route | Promise | Renderer | Also read |
| --- | --- | --- | --- | --- |
| All Projects | `#/projects/all` | Saved projects, revisions, save and recovery status | `project-workspaces.js` · `all` | `vme-client.js`, `vme-project-import.js` |
| Video Editor | `#/projects/video` | Bin, preview, tracks, clips, transitions, markers, render queue, plus inspector and tool panels | `project-workspaces.js` · `createVideoEditorRenderer` | Panel versus command modules are split in [WRITER-FACTS.md](WRITER-FACTS.md). Labels in `controls/06-projects.md` |
| Deliverables | `#/projects/deliverables` | Final renders, packages, manifests, delivery history | `project-workspaces.js` · `deliverables` | |

The video editor is one route and many tools. Keep a single route heading so the table of contents still matches the tab. Inside it, use one subsection per panel in `controls/06-projects.md`. Command modules are gestures, not headings of their own.

## System

### Models — eleven tabs — `#/models/connect`

Find models, manage downloads, and choose how they run.

| Tab | Route | Promise | Renderer | Also read |
| --- | --- | --- | --- | --- |
| Connect | `#/models/connect` | First connection, primary chat model, guided next steps | `model-workspaces.js` · `connect` | `first-connection.js`, `setup-chat-bridge.js` |
| Library | `#/models/library` | Definitions, revisions, formats, capabilities, licenses, storage, readiness. Separate from loaded instances | `model-workspaces.js` · `library` | |
| Install | `#/models/install` | Review dependency, license, disk, and qualification before a download or build | `app.js` · `renderModelsInstall`, `renderModelsInstallSnapshot`, `renderComponentManagement`, `renderComponentOfferDetail` | `components-client.js`, `pack-acquisition.js`. Some action verbs are variables; the headings are in `controls/07-models.md` |
| Load | `#/models/load` | Device, memory, placement, and control-plane reserve before an explicit load | `model-workspaces.js` · `load` | |
| LM Studio | `#/models/lmstudio` | LM Studio load settings and owned instances. Inference uses the endpoint API | `model-workspaces.js` · `lmstudio` | `lm-studio-workspace.js` |
| Loaded | `#/models/loaded` | Active instances, replicas, endpoints, unload and reload | `model-workspaces.js` · `loaded` | |
| Routes | `#/models/routes` | Pools, endpoints, placements, limits, costs, fallbacks, routing reasons | `app.js` · `renderModelsRoutes` | `model-route-selection-panel.js` |
| Connections | `#/models/connections` | Saved API routes, context, concurrency, timeouts, credential references. Changes apply on restart | `model-workspaces.js` · `connections` | `endpoint-settings.js`, `endpoint-key-intake.js`, `connector-accounts.js` |
| Capacity | `#/models/capacity` | GPU, RAM, context, queue, quota, what-if placement, and the reviewed inference-team panel | `model-workspaces.js` · `createCapacityRenderer` / `renderTeamControls` | Team specs and the Apply boundary are in [WRITER-FACTS.md](WRITER-FACTS.md) |
| Engines | `#/models/engines` | Readiness for vLLM, llama.cpp families, TTS, Omni, hosted, CLI, and other catalog engines | `model-workspaces.js` · `engines` | chapter 12 catalog |
| Playground | `#/models/playground` | Direct test of one model and route. No implicit memory and no new agent | `model-workspaces.js` · `playground` | |

### Operations — seven tabs — `#/operations/overview`

| Tab | Route | Promise | Renderer | Also read |
| --- | --- | --- | --- | --- |
| Overview | `#/operations/overview` | Short live summary: service, operations, attention, collector freshness | `app.js` · `renderOperationsOverview` | |
| Observe | `#/operations/observe` | Workers, optional components, routes, broker leases, host counters | `app.js` · `renderOperationsObserve` | |
| Evaluate | `#/operations/evaluate` | Baselines, candidate evidence, archive readiness, promotion boundaries | `work-operations-workspaces.js` · `evaluate` | |
| Training | `#/operations/training` | Reports training-related component offers and cost hints. The renderer never downloads, builds, allocates a GPU, or starts a run | `work-operations-workspaces.js` · `trainingRenderer` | Buttons: Refresh catalog, Open model components (`#/models/engines`) |
| Respond | `#/operations/respond` | Incident picture from host pressure, resources, operation state, and sanitized logs | `work-operations-workspaces.js` · `respond` | |
| Govern | `#/operations/govern` | Capability catalog, scopes, contracts, current authority boundaries | `work-operations-workspaces.js` · `govern` | `governance-workspaces.js` |
| Investigate | `#/operations/investigate` | Activity log: recent sanitized metadata, newest first. Message detail loads only when requested. Not a trace replay tool | `app.js` · `renderOperationsInvestigate`, `renderOperationsLogsSnapshot` | |

### API — four tabs — `#/api/server`

| Tab | Route | Promise | Renderer |
| --- | --- | --- | --- |
| Server | `#/api/server` | One ingress, authentication posture, runtime identity, private workers. Mounts `createServerAccessPanel` | `app.js` · `renderApiServer` |
| Routes | `#/api/routes` | Searchable capabilities and generated OpenAPI | `app.js` · `renderApiRoutes` |
| Clients | `#/api/clients` | Client identity, scopes, limits, and audit, without secret values. Also mounts server access in clients mode | `app.js` · `renderApiClients` / `renderApiClientsSnapshot` |
| Documentation | `#/api/documentation` | Live OpenAPI, examples, error and event contracts | `app.js` · `renderApiDocumentation` |

Read `api-client.js` for how the UI validates the catalog, the contract manifest, and examples.

### Settings — six tabs — `#/settings/general`

| Tab | Route | Promise | Renderer | Also read |
| --- | --- | --- | --- | --- |
| General | `#/settings/general` | Welcome guide only. Hide Welcome / Show Welcome, and Open Welcome while the guide is visible. No notification or language control is rendered | `app.js` · `renderGeneralSettings` | `settings-client.js`. Key `general.show_welcome` |
| Appearance | `#/settings/appearance` | Nine theme cards, Comfortable / Compact, Restrained / Reduced, Reset appearance | `app.js` · `renderAppearance` | Keys `appearance.theme`, `appearance.density`, `appearance.motion`. Names in [WRITER-FACTS.md](WRITER-FACTS.md) |
| Intelligence | `#/settings/intelligence` | Directory into Chat and Models, Accounts panel, capability and component lists. No extra durable keys | `settings-workspaces.js` · `createRenderer` | `connector-accounts.js` |
| Creation | `#/settings/creation` | Directory into Create, Media, and the video editor. Per-job values stay on those pages. No extra durable keys | `settings-workspaces.js` · `createRenderer` | |
| System | `#/settings/system` | System truth and runtime updates. Install, engines, API, and logs stay on their own pages | `settings-workspaces.js` · `createRenderer` | `runtime-update-panel.js`. Host storage is on `#/media/library`. Server access is on `#/api/server` |
| Advanced | `#/settings/advanced` | Contracts, compatibility, diagnostics, and the public capability catalog. No extra durable keys | `settings-workspaces.js` · `createRenderer` | Self-build readiness is used from `#/operations/govern` |

## Shell states that are not tabs

Document these once in the window chapter and point back to them:

- Primary navigation groups and the short marks (HI, AR, CH, WK, CR, MD, PJ, AI, OP, AP, ST).
- Secondary tab rail and `secondary-tab-visibility.js` keeping the selected tab in view.
- Nine themes in `THEMES`.
- Lazy workspace loading and the retry panel in `lazyWorkspaceFactory`.
- Product-state transport on `uiState.productState` (`finite-sse` in the initial state).
- Deep links that pass `artifactId`, `capabilityId`, or `componentId`.
- Shut down is the top-bar button `Shut down` (`index.html` `#shutdown-open`), not a Settings control. The dialog title is "Shut down Agent Rocko?" with Keep running and Shut down. Confirm posts `/system/shutdown` with confirmation `shutdown-agent-rocko`. Status lines: "Stopping all Agent Rocko processes...", "Stopped. Closing Agent Rocko...", and a timeout line if the request exceeds 15 seconds. `app.js` `openShutdownDialog` / `requestShutdown`.

## Pages that are easy to over-claim

| Page | What the navigation copy already limits |
| --- | --- |
| `#/create/text` | AnyGPT text-chat. Other modalities stay unavailable on this tab |
| `#/models/playground` | Not a Chat and not a new orchestrator |
| `#/models/connections` | Saved credential references. Values are not the page's subject. Changes apply on restart |
| `#/operations/training` | Catalog report only. Refresh catalog and Open model components. No run control |
| `#/operations/investigate` | Sanitized log index. Trace search and replay are later layers |
| `#/api/clients` | No secret display. Unsupported mutations stay explicit |
| `#/media/lineage` | Exact manifest facts. No inferred parent links |
| `#/chat/manage` | Actions without write authority stay disabled |
