# A14-U The pages (the web UI)

Share: everything under `src/agent_rocko/ui/` (119 files: 117 JavaScript, 1 CSS, 1 HTML, about 90,600 lines, 4.8 MB) plus three Python files, `src/agent_rocko/served_ui.py`, `src/agent_rocko/first_party_ui.py` and `src/agent_rocko/first_party_ui_probe.py`. The HTTP server and its API routes (the rest of `served_ui.py`) are mapped by the other worker (A14 server and browser-control part); see "Connections" for the hand-over.

## In one paragraph

This is the screen a person actually uses. It is one web page (a single-page app) that the Windows host shows inside a WebView2 window. The page has eleven areas (Welcome, Home, Chat, Work, Create, Media, Projects, Models, Operations, API, Settings) with 57 tabs in all, and every tab is a page that reads or changes AR through the server on `http://127.0.0.1:10190`. There is no build step and no framework: the browser loads plain JavaScript modules exactly as they sit in `src/agent_rocko/ui/`. The Python side is a small set of files: `served_ui.py` hands out the page and its files, and `first_party_ui.py` gives the page a protected session (cookie plus a CSRF token) and turns its calls into calls on the shared application-service registry.

## How it works

Opening the UI:

1. The Windows host (`native/windows_host/src/main.c`) starts AR in the distro, waits for it to answer, then its launcher page asks the host for the address (`appUrl`, `main.c:1066-1070`, `http://127.0.0.1:<port>`) and navigates the window there (`main.c:574`). AR's default port is 10190 (`src/agent_rocko/product_registry.py:20`).
2. `GET /` is answered by `do_GET` in `src/agent_rocko/served_ui.py:2751` (the `path == "/"` branch at `:2789`) with `index.html`. The bytes were read once at server start by `_load_ui_bundle` (`served_ui.py:815`, called at `:955`) and sit in memory.
3. `index.html:10-11` links `/ui/app.css` and loads `/ui/app.js` as `type="module"`. Every `import "./x.js"` becomes `GET /ui/x.js`, answered from the in-memory table `ui_assets` (`served_ui.py:2797`), built from the allow-list `_UI_ASSET_SPECS` (`served_ui.py:169`).
4. On `DOMContentLoaded`, `start()` (`src/agent_rocko/ui/app.js:10996`) reads saved preferences, draws the side navigation from the `NAVIGATION` table (`app.js:75`), reads the route from the URL hash (`routeFromHash`, `app.js:487`; routes look like `#/chat/conversation`) and calls `activateRoute` (`app.js:10401`).
5. `activateRoute` calls `renderWorkspace` (`app.js:10359`), which looks the tab up in `MOUNTED_WORKSPACE_RENDERERS` (`app.js:10299`). Either the renderer is a function inside `app.js` itself, or it is a lazy loader (`lazyWorkspaceFactory`, `app.js:10079`) that fetches one of nine big page modules on first use (`import(...)` at `app.js:10128-10287`), shows "Opening workspace..." and then mounts the page.
6. `initializeServerClients` (`app.js:10967`) reads Settings first (`initializeSettings`, `app.js:935`), then starts the product-state poller (`productStateClient.start()`) and then looks up the master agent "Rocko" with retries (`initializeOrchestratorSelection`, `app.js:10945`).

One call from the page to the server:

1. A page module calls a typed client (for example `ConversationClient`, `SettingsClient`, `ComponentsClient`). Each client wraps one shared `FirstPartyApplicationClient` (`src/agent_rocko/ui/application-client.js:644`), created once in `app.js:380`.
2. On its first call the client opens a session: `GET /api/ui/session` (`application-client.js:768`). On the server `_ui_session` (`served_ui.py:1394`) calls `FirstPartyUiHttpAdapter.open_session` (`first_party_ui.py:1143`) and `FirstPartyUiSessionAuthority.issue_or_resume` (`first_party_ui.py:454`). The answer carries a CSRF token and a cookie `agent_rocko_ui_session` (`Path=/api/ui`, `HttpOnly`, `SameSite=Strict`; `first_party_ui.py:1750`).
3. Each later call is `fetch("/api/ui/v1" + path)` with marker, request-id, CSRF and timeout headers (`application-client.js:905-913`, `invoke` at `:829`). The server routes it through `_ui_api` (`served_ui.py:1454`) to `FirstPartyUiHttpAdapter.handle` (`first_party_ui.py:1283`). That checks loopback peer, Host, the UI marker, `Sec-Fetch-Site: same-origin` and Origin (`_validate_browser_request`, `first_party_ui.py:1655`), rewrites `/api/ui/v1/x` to `/api/v1/x` (`_canonical_service_path`, `first_party_ui.py:1801`), finds the route in the `ApplicationServiceRegistry`, checks session, CSRF, rate and size limits (`authorize`, `first_party_ui.py:553`) and runs `registry.invoke` (`first_party_ui.py:1348`). The browser accepts only a bounded JSON reply with a `Content-Length` (`readBoundedJson`, `application-client.js:104`).
4. Chat turns and a few other calls use a stream. The page sends `Accept: text/event-stream`; the server writes `id/event/data` lines with a keep-alive comment every 15 seconds (`served_ui.py:1506-1545`, `_StreamHeartbeat` at `:93`); the page reads the body with a `fetch` reader and its own parser (`stream()` at `application-client.js:982`, `IncrementalEventStreamParser` at `:160`, `readBoundedEventStream` at `:364`). The chat turn itself is `POST /orchestrators/chat` with `action: "send"` (`conversation-client.js:2326`).

How the screen stays current: `ProductStateClient` (`product-state-client.js:237`) polls `/product/state` every 10 seconds (`pollIntervalMs`, `:245`) through `RecursivePollScheduler` (`poll-scheduler.js:25`). Each poll is a short two-event stream, with a plain JSON read as fallback (`_readSnapshot`, `:503`). `app.js` subscribes (`app.js:11053`) and `handleProductState` (`app.js:10695`) updates the top-bar state, the agent directory and the mounted page (`onProductState`). Polling stops while the window is hidden (`visibilitychange`, `app.js:11037`) and is torn down on `pagehide` (`app.js:11041`).

## Where to start reading

1. `src/agent_rocko/ui/index.html:1` - the whole page shell (134 lines); the only HTML file. Every page is drawn into `#workspace-panel`.
2. `src/agent_rocko/ui/app.js:75` - the `NAVIGATION` table: every workspace, tab, title and description. This is the map of the product's pages.
3. `src/agent_rocko/ui/app.js:10299` - `MOUNTED_WORKSPACE_RENDERERS`, the table that says which function or module draws each tab, and `renderWorkspace` at `:10359`.
4. `src/agent_rocko/ui/application-client.js:644` - `FirstPartyApplicationClient`, the only code in the UI that calls `fetch`; every limit and retry rule of the browser-to-server link is here.
5. `src/agent_rocko/served_ui.py:169` - `_UI_ASSET_SPECS` (the list of served files), `_load_ui_bundle` at `:815`, the `do_GET` static branch at `:2789-2805`, and `_ui_session`/`_ui_api` at `:1394`/`:1454`.
6. `src/agent_rocko/first_party_ui.py:1087` - `FirstPartyUiHttpAdapter`, and `FirstPartyUiSessionAuthority` at `:403`: what the server checks on every UI request.
7. `src/agent_rocko/ui/product-state-client.js:237` - how the live state arrives.
8. `src/agent_rocko/ui/conversation-client.js:2290` - `_executeTurn`, the chat turn from send to saved result; the largest piece of client logic.

## Every file

Descriptions come from header comments, exported names, imports and the routes each file calls; I did not read every function body. Line counts are the skeleton's. Rows marked "(from name)" lean on the name and exports only. A "page" below means one tab in the `NAVIGATION` table.

### Python

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/served_ui.py` | 3373 | The one AR HTTP listener (`make_server`, `:833`; `make_server_from_checkpoint`, `:3305`). For the UI: serves `index.html` and the 118 `/ui/*` files from memory with a strict CSP (`:474`), opens the browser session (`_ui_session`) and forwards `/api/ui/v1/*` (`_ui_api`). The rest of the file (remote `/api/v1`, OpenAI-compatible routes, TTS/Omni/VME/harness legacy routes, artifact delivery, OAuth callback) belongs to the other worker. Bounded thread pool (`_BoundedThreadingHTTPServer`, `:492`). |
| `src/agent_rocko/first_party_ui.py` | 1990 | Browser sessions and the UI-to-registry bridge. `FirstPartyUiSessionAuthority` keeps sessions in memory (max 32, idle 30 min, lifetime 8 h; `:201-212`), CSRF tokens, per-session rate/size/replay limits, request cancellation and the `FIRST_PARTY_UI_INITIAL_SCOPES` list (45 scopes, `:96`). `FirstPartyUiHttpAdapter` validates and runs each request (see How it works). `load_first_party_ui_owner` (`:363`) keeps one persistent owner identity in `identity/first-party-ui.sqlite3`. Also the page-poll marking (`:57-95`). |
| `src/agent_rocko/first_party_ui_probe.py` | 181 | Test-only client: opens a UI session with a cookie jar over loopback and calls `/api/ui/v1/*` routes and `/system/shutdown`, without a browser. Used by `tests/packaging/test_portable_contract.py` and `tests/foundation/test_versioned_query_transport.py`. |

### Page shell, transport and shared state (`src/agent_rocko/ui/`)

| File | Lines | What it does |
|---|---|---|
| `index.html` | 134 | The shell: top bar, side navigation, workspace header and tab strip, "live updates unavailable" notice, shutdown dialog, `<noscript>` message. Loads `app.css` and `app.js` (module). |
| `app.css` | 9132 | The single stylesheet: nine themes (`data-theme`), density, motion and sidebar variants, and the layout of every page. All CRLF. |
| `app.js` | 11062 | The shell and 19 of the pages. Holds `NAVIGATION` (`:75`), the nine themes (`:261`), the client singletons (`:380`), routing (`:466-553`), the lazy loaders (`:10079-10300`), product-state handling (`:10695`), shutdown (`:10770`) and start-up (`:10996`). Pages written inside it: Home, General settings, Operations overview and Health, Work Active/Agents/Inbox, Models Install and Routes, Create Studio, Media Library/Player/Sources, four API pages, Appearance and the Chat conversation (`:8254-10027`). No exports. |
| `application-client.js` | 1093 | `FirstPartyApplicationClient`: session bootstrap, `invoke`, `stream`, cancel, read de-duplication (`ReadRequestCoordinator`, `:467`), transport lanes (`:601`), bounded JSON and event-stream parsing, retry rules. The only file that calls `fetch`. |
| `product-state-client.js` | 595 | `ProductStateClient`: polls `/product/state` and `/product/state/supplemental`, keeps the snapshot, lets pages subscribe, pauses when the window is hidden. |
| `poll-scheduler.js` | 206 | `RecursivePollScheduler`: one non-overlapping timer loop with back-off and jitter. |
| `settings-client.js` | 684 | `SettingsClient`: reads and writes effective settings (`/settings`, `/settings/actions`) and migrates the old browser-stored preferences. |
| `workspace-registry.js` | 764 | `WorkspaceRegistry`: bounded set (256 handles, 4 "hot") of open Canvas workspaces per agent, with suspend and dispose. |
| `ui-presentation.js` | 166 | Inline icons, Rocko picture, avatars, media-type labels and the Home page body (`homeWorkspace`). |
| `ui-states.js` | 86 | Shared loading, empty and error panels and friendly error text. |
| `page-guides.js` | 13 | The "Page help" fold-out built from each tab's title and description. |
| `connection-notice.js` | 13 | Decides when the "live updates unavailable" banner shows. |
| `secondary-tab-visibility.js` | 22 | Keeps the selected tab in view when the tab strip is crowded. |
| `debug-report.js` | 119 | Builds the bounded, redacted support report from recent browser incidents; reads `/logs` and `/system/health`. |
| `rocko-brand.js` | 3 | One 66 KB line: the Rocko picture as a base64 WebP data URI (`ROCKO_PICTURE`). |
| `setup-chat-bridge.js` | 23 | One in-memory hand-off of a prepared prompt to the chat composer (never sent automatically). |
| `setup-hardware.js` | 16 | Validates the hardware answer (host resources and GPUs) shared by Welcome and the connection form. |

### Chat and agent pages

| File | Lines | What it does |
|---|---|---|
| `conversation-client.js` | 3041 | `ConversationClient`: per-agent chat state machine: open, load older, send (stream), cancel, approvals, activity polling, follow-ups, reconcile after a lost turn. Calls `/orchestrators` and `/orchestrators/chat`. |
| `conversation-routing-preflight.js` | 76 | Advisory "can this chat be routed" check, retried on its own with growing delay (10 s up to 60 s). |
| `saved-chat-activity.js` | 476 | Validates and formats the saved activity of a chat: tool counts, model labels, wait states, failure explanations. |
| `chat-markdown.js` | 117 | Small inert Markdown subset for chat replies. |
| `chat-artifact-actions.js` | 34 | Buttons that open the files named in a chat reply in Media (navigation only). |
| `chat-canvas.js` | 184 | Splits the chat view to show a Canvas beside the conversation; loads Canvas on demand. |
| `endpoint-key-intake.js` | 26 | Detects an API key typed into chat, masks it and sends only a reference to the model. |
| `execution-grant-panel.js` | 77 | Shows the standing permissions a chat has granted. |
| `workspace-task-permissions.js` | 290 | Form and validation for a chat's workspace-task permission (paths, commands). |
| `isolated-build-options.js` | 17 | Validates the saved-candidate ids a review may use. |
| `agent-picker.js` | 112 | Remembers recently visited agents and builds the agent picker rows. |
| `new-agent-dialog.js` | 105 | Short "new agent" dialog that uses the same creation actions as the Team page. |
| `model-switch-dialog.js` | 121 | Dialog to choose another existing model route for an agent. |
| `model-route-selection-panel.js` | 90 | Preferred model routes for a new agent. |
| `agent-profile-panel.js` | 71 | Saved agent profile that copies form values (never grants anything). |
| `orchestrator-client.js` | 914 | `OrchestratorClient`: agents ("capsules"), workflow lists and reads, campaigns, executions, plus `startNewChat`. Calls `/orchestrators`, `/orchestrators/actions`. |
| `orchestrator-workspaces.js` | 2415 | Chat > Process, Team, Context, Files & results, Checks and Manage pages. |
| `orchestration-workflow-panel.js` | 941 | The workflow panel of the Process page: list, inspect, draft, run, recover. |
| `orchestration-run-panel.js` | 181 | One saved execution, read once on inspection; output paging on request. |
| `workflow-directory-panel.js` | 113 | Lazy cross-agent workflow directory. |
| `workflow-recovery-controls.js` | 66 | "Model recovery" form (retry and backup choices) for a workflow. |
| `capsule-memory-panel.js` | 600 | Context page memory panel for one agent: search and recall of saved conversation memory. Mixed line endings. |
| `execution-history-panel.js` | 202 | Saved execution history list and recall (`/history`). |
| `session-context-status.js` | 29 | Turns the context-status answer into display rows (model, context limit, cache, history). |
| `skill-candidate-panel.js` | 243 | Proposed skill capture; saving never activates a skill. |
| `self-build-readiness.js` | 25 | Plain-words summary of promotion readiness for self-build. |
| `governance-client.js` | 664 | `GovernanceClient`: skills, implementation search, self-model, model routes, self-build, application update, cancel. Calls `/implementation`, `/self-build/*`, `/models/fleet`, `/orchestrators/actions`. |
| `governance-workspaces.js` | 1460 | Controls built into Chat and Operations pages: workload editor, process/team/manage governance controls, implementation browser, self-awareness workbench. |
| `workspace-checkpoints.js` | 547 | Workspace copy checkpoints panel; downloads a file only when its bytes match the receipt. Calls `/workspaces`, `/workspaces/actions`. |
| `canvas-client.js` | 1210 | `CanvasClient` and `CanvasDocumentClient`: canvas directory, snapshots, events, commands. Calls `/canvases`, `/canvases/actions`. |
| `canvas-workspace.js` | 1987 | Chat > Canvas page: canvas view, node edits, viewport fit, file hand-off. Also calls `/canvases/preview` and `/browser/actions`. |
| `canvas-browser-tools.js` | 321 | Canvas forms for browser research and browser file requests. |
| `canvas-managed-preview.js` | 351 | Managed web-app preview in Canvas and the "add a playable app" hand-off form. |

### Work, Operations, Settings, API and Models pages

| File | Lines | What it does |
|---|---|---|
| `work-view-model.js` | 496 | Validators and helpers for operation and agent summaries (`buildCapsuleHierarchy`). |
| `work-operations-workspaces.js` | 1204 | Work > Workers, Schedules, History and Operations > Compare, Training, Incidents, Rules & approvals, Investigate pages. |
| `operations-client.js` | 337 | `OperationsClient`: inventory, one operation, supplemental state, logs, host resources, inbox. Calls `/logs`, `/observability`, `/resources`, `/operations/{id}`, `/product/state*`. |
| `operations-view-model.js` | 1334 | Strict validators for operation, event, resource and log answers, plus the log-dashboard query builder and row helpers. |
| `settings-workspaces.js` | 773 | Settings > Intelligence, Creation, System and Advanced pages. |
| `connector-accounts.js` | 610 | Settings > Intelligence "Accounts" panel for external connectors; tokens go to the server vault. Calls `/connectors/actions`. |
| `runtime-update-client.js` | 109 | Reads runtime-update state and runs the quiet monitor that raises notices. |
| `runtime-update-panel.js` | 161 | Settings > System panel for runtime updates (from name and imports). |
| `retention-preview-panel.js` | 98 | Settings > System storage-cleanup preview (read only; polls a background scan). |
| `host-storage-panel.js` | 145 | Artifact storage budget, speech temporary-file cleanup and the Windows host's browser-cache cleanup (calls `window.appStorage`). |
| `server-access-panel.js` | 217 | API > Server and API > Clients panel: credentials, exposed model connections, network access. Calls `/server*`. |
| `api-client.js` | 195 | `ApiClient`: `/capabilities` and `/contracts` (manifest, OpenAPI, examples), validated. |
| `model-workspaces.js` | 5888 | Models > Connect AI, Library, Load local, Loaded, LM Studio, Saved connections, Capacity, Engines and Playground pages. Calls `/models/fleet`, `/models/hub`, `/models/hub/actions`, `/models/catalog`, `/models/inference`, `/resources`. |
| `first-connection.js` | 495 | The "connect your first AI" page body (CLI login, hosted API, local model); used by Welcome and Models > Connect AI. |
| `welcome-workspace.js` | 211 | Welcome > Start Here page. |
| `setup-options.js` | 494 | The setup choices (CLI accounts, models, reasoning levels, local setups) for first connection. |
| `endpoint-settings.js` | 1014 | Models > Saved connections page: hosted services, CLIs, backups; reads the Windows guardian's answers. |
| `lm-studio-workspace.js` | 720 | Models > LM Studio page. |
| `on-demand-setup.js` | 58 | Enables an exact recipe for later use; never starts a model. |
| `components-client.js` | 1934 | `ComponentsClient`: optional components, packs and native installs (review, acquire, install, verify). Calls `/components`, `/components/actions`. |
| `pack-acquisition.js` | 119 | One tab-owned pack download; keeps identities only. |
| `native-install-limits.js` | 18 | Timeout limits for source builds versus downloads. |

### Create, Media and Projects pages

| File | Lines | What it does |
|---|---|---|
| `creative-workspaces.js` | 6042 | Create > Speech, Image & Video, Music & Audio, Specialist Text and Workflows (Comfy) pages. |
| `finish-workspace.js` | 1426 | Create > Audio Edit & Finish page. |
| `media-process-client.js` | 1060 | `MediaProcessClient`: audio effects, peaks, finish analyze/submit/recover. Calls `/media/audio`, `/media/finish`. |
| `artifact-client.js` | 1118 | `ArtifactClient`: file lists, details, media pages, curation, verify, delete, export, storage and retention; builds the native content path `/api/ui/v1/artifacts/{id}/content` (`:723`). |
| `media-library-controls.js` | 38 | Image viewer pan/zoom and the Media source fields. |
| `media-library-view-model.js` | 75 | Media search and filter state rules and curation preview. |
| `media-operation-inputs.js` | 32 | Reads the saved inputs of a producing job for the Sources page. |
| `media-picker.js` | 83 | Read-only media chooser that only fills a draft. |
| `media-thumbnails.js` | 115 | Decorative thumbnails: one decoder, visible tiles, bounded cache. |
| `hosted-media-panel.js` | 197 | Hosted provider media jobs panel (`/media/hosted`); polls only while visible. |
| `curation-unicode.js` | 10 | Generated Unicode case-fold table for curation (`packaging/generate_curation_unicode.py`). |
| `tts-client.js` | 1593 | `TTSClient`: speech catalog, voices, workers, synthesis, transcription, jobs. Calls `/tts/actions`, `/tts/synthesis`, `/tts/transcription`. |
| `tts-voice-batch.js` | 109 | Batch voice import and audition. |
| `tts-whisper-panel.js` | 84 | Whisper size cache controls (never downloads or starts). |
| `tts-worker-panel.js` | 180 | Speech worker controls; explicit refresh only. |
| `creator-field-copy.js` | 164 | Plain-words labels and help for speech and Omni fields. |
| `creator-production-panel.js` | 223 | Saved creator production plan and its status panel. |
| `asr-choices.js` | 93 | Generated Whisper choices (`packaging/linux/generate_asr_ui_choices.py`; "do not edit"). |
| `asr-validation.js` | 23 | Validates a transcription request. |
| `omni-client.js` | 1029 | `OmniClient`: Omni engine catalog, workers, assets, generate/recover/cancel, MiniMax runtime. Calls `/omni/actions`, `/omni/generate`. |
| `comfy-client.js` | 1568 | `ComfyClient`: instances, start/stop, extensions, model search, workflow catalog and templates, compile/submit/wait/cancel. Calls `/comfy/actions`, `/comfy/workflows`. |
| `comfy-extensions-panel.js` | 137 | Comfy extension manager panel. |
| `comfy-extension-search.js` | 50 | Comfy extension search control. |
| `comfy-extension-preparations.js` | 113 | Comfy extension preparation list. |
| `comfy-extension-publications.js` | 153 | Comfy extension install controls and publication history. |
| `comfy-model-search.js` | 50 | Comfy model search control. |
| `comfy-placement.js` | 84 | Normalizes and shows where a Comfy model will be placed. |
| `comfy-preview-panel.js` | 79 | Comfy workflow preview panel. |
| `comfy-requirements-panel.js` | 69 | Comfy workflow requirements and bindings panel. |
| `project-workspaces.js` | 5791 | Projects > All Projects, Video Editor and Deliverables pages; chunked media upload (`/vme/media-upload`). |
| `vme-client.js` | 2075 | `VMEClient`: video projects, timeline, render, audio, beats, transcription, speech, production. Calls `/vme/*`. |
| `vme-creator-workspaces.js` | 798 | Audio-generation, beat-analysis and transcription forms used by the Creator pages. |
| `vme-live-player.js` | 3908 | Live timeline preview; generated from a donor `player.js` by `artifacts/maintenance/port19-vme-live-preview/make_live_player.py`, then adapted. |
| `vme-live-preview.js` | 133 | Turns a saved project into the live player's read-only view and mounts it. |
| `vme-timeline-edits.js` | 290 | Trim, split, delete and nudge commands and the undo/redo history. |
| `vme-edit-modes.js` | 194 | Overwrite, Insert and Free edit modes; selection helpers. |
| `vme-layers.js` | 139 | Layer command builders (add, move, duplicate, lock, mute). |
| `vme-media-placement.js` | 162 | "Send selected media to the timeline" placement rules. |
| `vme-beat-tools.js` | 365 | Beat-based auto-edit tools (cuts, snap, split, montage). Mixed line endings. |
| `vme-curve-editor.js` | 137 | Clip volume/curve editor. |
| `vme-effect-clipboard.js` | 77 | Copy and paste of effect stacks; clear timeline. |
| `vme-motion-presets.js` | 230 | Motion presets written as transform keyframes. |
| `vme-text-style.js` | 295 | Text clip style, animation and keyframe commands. |
| `vme-json-snippets.js` | 1791 | Data: adapted donor presets and supported animation targets for the JSON editor. |
| `vme-json-studio.js` | 176 | JSON project editor with snippets and local drafts. |
| `vme-project-import.js` | 78 | Donor project import and relink panel. |
| `vme-speech-panel.js` | 188 | Speech-on-timeline panel. |

## Connections

- Called by:
  - `src/agent_rocko/cli.py:206-207, 2992` imports and calls `make_server_from_checkpoint` (the `serve` composition); `cli.py:2135` calls `load_first_party_ui_owner`; `cli.py:834` installs the page-poll rule through `set_page_poll_rule`; `cli.py:3015` waits on `FIRST_PAGE_SESSION`.
  - `src/agent_rocko/legacy_api.py:1568` re-exports `ServedUIServer`, `make_server`, `make_server_from_checkpoint`.
    *removed 2026-11-23 (commit 4b373b2): `legacy_api.py`*
  - `first_party_ui_probe.py` is called only by tests.
  - The Windows host window loads the UI (see "How the UI is served and shown").
- Calls (Python side): `application_services` (the registry the UI routes into), `application_service_http` (request/response types), `bounded_json`, `remote_ingress` (bind policy, authority), `product_application_services` and `product_artifacts` (core services, artifact bytes), `connector_application_services` (OAuth callback path), `model_harness_runtime`, `model_provider`, `openai_compatibility`, `repository_vertical_slice`, `connection_authority`, `vme_project_store`, `installed_runtime`, `catalog_overlay`, `job_document_store` (owner identity file), `person_clock` (page time zone), `log_failure`.
- Calls (browser side): the server routes listed per page below, all under `/api/ui/v1`, plus two host-provided functions on `window`: `closeApp` (`app.js:10784`) and `appStorage` (`host-storage-panel.js:69`).
- Hand-over to the other worker: the UI's work ends at `FirstPartyUiHttpAdapter.handle` calling `ApplicationServiceRegistry.invoke` (`first_party_ui.py:1348`). What each route does (`/orchestrators`, `/components`, `/models/fleet`, `/vme/*` and so on) is defined by the application-service bindings, mapped in the server area. In `served_ui.py` the UI part is lines 1-160 (limits), 169-473 (asset list), 474-489 (headers), 492-596 (server class), 815-830 (bundle loader), 1394-1635 (`_ui_session`, `_ui_api`) and the static branch at 2789-2805. Lines 1636-1960 (OpenAI-compatible and remote API), 1967-2370 (artifact delivery, shared: the UI reaches it through `_ui_api`, `served_ui.py:1474-1493`), 2375-2715 (harness, Omni, VME, TTS proxy) and the other `do_*` methods belong to the server mapping.
- Runs as: the Python side runs inside the one AR server process in the distro (`ThreadingHTTPServer` with at most 64 handler threads, `served_ui.py:151, 492`). The JavaScript runs on Windows, inside the host's WebView2 window. `first_party_ui_probe.py` runs only in test processes.

## The pages

Address form is `#/<workspace>/<tab>`. "In `app.js`" means the page function is inside `src/agent_rocko/ui/app.js` (line given). Routes are paths under `/api/ui/v1` taken from the route strings in the page's files; where a module serves many tabs the routes are listed for the module, not per tab ("(module)"). The per-tab routes were deduced from those strings and from the clients each page is given, not traced call by call.

| Page (workspace / tab) | Files that build it | Main server routes |
|---|---|---|
| **Welcome** / Start Here | `welcome-workspace.js`, `first-connection.js`, `setup-options.js`, `setup-hardware.js`, `rocko-brand.js` | `/models/fleet`, `/resources`, `/components` (+`/actions`) |
| **Home** / Overview | In `app.js:1156` (`renderHome`) plus `ui-presentation.js` (`homeWorkspace`) | none of its own: reads the polled `/product/state` |
| **Chat** / Chat | In `app.js:9951` (`renderConversationFoundation`, view code `:8254-9936`); `conversation-client.js`, `saved-chat-activity.js`, `chat-markdown.js`, `chat-artifact-actions.js`, `chat-canvas.js`, `execution-grant-panel.js`, `workspace-task-permissions.js`, `endpoint-key-intake.js`, `model-switch-dialog.js`, `new-agent-dialog.js`, `agent-picker.js` | `/orchestrators` (reads), `/orchestrators/chat` (send stream, cancel, approvals), `/orchestrators/actions`, `/models/fleet` |
| Chat / Canvas | `canvas-workspace.js`, `canvas-client.js`, `canvas-browser-tools.js`, `canvas-managed-preview.js`, `workspace-registry.js` | `/canvases`, `/canvases/actions`, `/canvases/preview`, `/browser/actions` |
| Chat / Process | `orchestrator-workspaces.js`, `orchestration-workflow-panel.js`, `orchestration-run-panel.js`, `workflow-directory-panel.js`, `workflow-recovery-controls.js`, `skill-candidate-panel.js`, `governance-workspaces.js` | `/orchestrators`, `/orchestrators/actions`, `/history`, `/operations/{id}` (module) |
| Chat / Team | `orchestrator-workspaces.js`, `agent-profile-panel.js`, `model-route-selection-panel.js`, `governance-workspaces.js` | same (module) |
| Chat / Context | `orchestrator-workspaces.js`, `capsule-memory-panel.js`, `session-context-status.js`, `execution-history-panel.js` | `/history`, `/orchestrators/actions` (module) |
| Chat / Files & results | `orchestrator-workspaces.js`, `artifact-client.js` | `/artifacts` (module) |
| Chat / Checks | `orchestrator-workspaces.js`, `governance-workspaces.js` | `/logs`, `/implementation`, `/self-build/*` (module) |
| Chat / Manage | `orchestrator-workspaces.js`, `governance-workspaces.js`, `self-build-readiness.js` | `/orchestrators/actions`, `/self-build/*`, `/models/fleet` (module) |
| **Work** / Active | In `app.js:2149` (`renderWorkActive`); `work-view-model.js`, `operations-client.js` | `/product/state`, `/product/state/supplemental`, `/operations/{id}` |
| Work / Agents | In `app.js:2427` (`renderWorkOrchestrators`) | `/product/state/supplemental`, `/orchestrators` |
| Work / Workers & reviews | `work-operations-workspaces.js` | `/product/state/supplemental`, `/orchestrators` |
| Work / Schedules | `work-operations-workspaces.js` | same (module) |
| Work / Inbox | In `app.js:2734` (`renderWorkInbox`); `operations-client.js` | `/orchestrators` (inbox read) |
| Work / History | `work-operations-workspaces.js`, `execution-history-panel.js` | `/history` |
| **Create** / Studio | In `app.js:5019` (`renderCreateStudio`): outcome cards that navigate | none |
| Create / Speech | `creative-workspaces.js`, `tts-client.js`, `tts-worker-panel.js`, `tts-whisper-panel.js`, `tts-voice-batch.js`, `creator-field-copy.js`, `media-picker.js` | `/tts/actions`, `/tts/synthesis`, `/tts/transcription`, `/resources` |
| Create / Image & Video | `creative-workspaces.js`, `omni-client.js` | `/omni/actions`, `/omni/generate`, `/resources` |
| Create / Music & Audio | `creative-workspaces.js`, `omni-client.js`, `vme-creator-workspaces.js` | `/omni/*`, `/vme/audio` (module) |
| Create / Specialist Text | `creative-workspaces.js`, `omni-client.js` | `/omni/*` |
| Create / Audio Edit & Finish | `finish-workspace.js`, `media-process-client.js`, `media-picker.js` | `/media/audio`, `/media/finish`, artifact content |
| Create / Workflows | `creative-workspaces.js`, `comfy-client.js`, `comfy-*.js` (7 files) | `/comfy/actions`, `/comfy/workflows` |
| **Media** / Library | In `app.js:5135` (`renderMediaLibrary`, about 1,650 lines); `artifact-client.js`, `media-library-*.js`, `media-thumbnails.js`, `hosted-media-panel.js`, `host-storage-panel.js`, `curation-unicode.js` | `/artifacts`, `/artifacts/actions`, `/artifacts/curation`, `/media/hosted`, `/tts/actions` (speech cache) |
| Media / Player | In `app.js:6838` (`renderMediaPlayer`); `artifact-client.js` | `/artifacts/{id}`, `/artifacts/{id}/content` (read by the browser's own audio/video/image elements, with the session cookie) |
| Media / Sources | In `app.js:7444` (`renderMediaLineage`); `media-operation-inputs.js` | `/artifacts`, `/operations/{id}` |
| **Projects** / All Projects, Video Editor, Deliverables | `project-workspaces.js`, `vme-client.js`, `vme-live-player.js`, `vme-live-preview.js`, the other `vme-*.js` helpers, `creator-production-panel.js`, `media-thumbnails.js` | `/vme/projects`, `/vme/timeline`, `/vme/render`, `/vme/audio`, `/vme/beats`, `/vme/transcription`, `/vme/speech`, `/vme/production`, `/vme/media-upload`, `/artifacts` |
| **Models** / Connect AI | `model-workspaces.js`, `first-connection.js`, `setup-options.js` | `/models/fleet`, `/resources` |
| Models / Library | `model-workspaces.js` | `/models/hub`, `/models/hub/actions`, `/models/catalog` |
| Models / Install | In `app.js:3946` (`renderModelsInstall`, plus component helpers `:2851-3920`); `components-client.js`, `pack-acquisition.js` | `/components`, `/components/actions` |
| Models / Load local | `model-workspaces.js` | `/models/fleet`, `/resources` |
| Models / Loaded | `model-workspaces.js` | `/models/fleet` |
| Models / LM Studio | `lm-studio-workspace.js`, `on-demand-setup.js` | `/models/fleet`, `/resources` |
| Models / Routes | In `app.js:4997` (`renderModelsRoutes`, via `mountModelsSupplemental`, `:4898`) | `/product/state/supplemental` (from name, not traced) |
| Models / Saved connections | `endpoint-settings.js` | `/models/fleet` |
| Models / Capacity | `model-workspaces.js` | `/resources`, `/models/fleet` |
| Models / Engines | `model-workspaces.js` | `/models/inference`, `/components` (module) |
| Models / Playground | `model-workspaces.js` | `/models/*` (module) |
| **Operations** / Overview | In `app.js:1191` (`renderOperationsOverview`); `operations-view-model.js` | `/product/state` |
| Operations / Health | In `app.js:1581` (`renderOperationsObserve`) | `/product/state/supplemental`, `/resources`, `/observability` |
| Operations / Compare, Training, Incidents, Rules & approvals | `work-operations-workspaces.js`, `governance-workspaces.js` | `/observability`, `/implementation`, `/self-build/*`, `/components` (module) |
| Operations / Investigate | `work-operations-workspaces.js`, `operations-view-model.js`, `debug-report.js` | `/logs` |
| **API** / Server | In `app.js:7774` (`renderApiServer`); `server-access-panel.js` | `/server`, `/server/clients`, `/server/client`, `/server/actions`, `/server/cli` |
| API / Routes | In `app.js:7919`; `api-client.js` | `/capabilities` |
| API / Clients | In `app.js:7982`; `server-access-panel.js` | `/server/*` |
| API / Documentation | In `app.js:8104`; `api-client.js` | `/contracts` (manifest, OpenAPI, examples) |
| **Settings** / General | In `app.js:1097` (`renderGeneralSettings`); `settings-client.js` | `/settings`, `/settings/actions` |
| Settings / Appearance | In `app.js:8160` (`renderAppearance`) | `/settings/actions` |
| Settings / Intelligence, Creation, System, Advanced | `settings-workspaces.js`, `connector-accounts.js`, `retention-preview-panel.js`, `runtime-update-panel.js`, `runtime-update-client.js` | `/settings`, `/components`, `/connectors/actions`, `/artifacts/*`, `/logs` (module) |

Every one of the 57 tabs in `NAVIGATION` has an entry in `MOUNTED_WORKSPACE_RENDERERS` (checked by script: 57 and 57, no differences); `renderReserved` (`app.js:8250`) is only a fallback.

Also on every page: the Shut down button (`app.js:10758-10802`, `POST /system/shutdown` with `confirmation: "shutdown-agent-rocko"`, then `window.closeApp()`), the "App notices" feedback list, and the connection banner.

## How the UI is put together

- No build step, no framework. The files in `src/agent_rocko/ui/` are what the browser runs. `pyproject.toml:49` ships `ui/*.html`, `ui/*.css`, `ui/*.js` as package data. There is no `package.json` under `tests` and no bundler, transpiler or minifier that I found. Libraries: none loaded from the network; the CSP (`served_ui.py:477`) only allows the same origin plus `data:`/`blob:` images and `blob:` media.
- Script loading: one entry, `<script type="module" src="/ui/app.js">` (`index.html:11`). `app.js` plus everything it reaches through static `import` is 55 JS files (about 2.2 MB with the CSS and HTML), all loaded on every start; nine big page modules are loaded on demand with `import()`: `canvas-workspace.js`, `creative-workspaces.js`, `finish-workspace.js`, `model-workspaces.js`, `orchestrator-workspaces.js`, `project-workspaces.js`, `settings-workspaces.js`, `welcome-workspace.js`, `work-operations-workspaces.js` (`app.js:9959, 10128-10287, 10520`). A script check found every one of the 117 JS files reachable from `app.js`.
- Module style: each page module exports a factory such as `createModelWorkspaceRenderers(dependencies)` (`model-workspaces.js:5795`). `app.js` hands it the clients and a few callbacks (`panel()`, `navigate`, `notify`, `makeIdentity`, `reportError`, `selectedArtifactId`...). The factory returns one render function per tab. A render function returns a mount object `{dispose, suspend, resume, onProductState}` (`workspaceMount`, `app.js:10039`) so `app.js` can stop a page's timers when the person leaves it or hides the window.
- DOM: built by hand with `document.createElement` and `textContent`. `innerHTML` is used only for fixed icon markup (`app.js:633, 6130`; `ui-presentation.js:28-37, 159`). There is no template system, no virtual DOM and no state library.
- Shared state: one `uiState` object in `app.js:282` (route, selected agent, theme, selected media file, pending hand-offs) and one `runtime` object (`app.js:343`). Page modules do not import it; they read it through callbacks. A page asks another page to open with `navigate(workspace, tab, context)` (`app.js:495`); `context` may carry only `artifactId`, `capabilityId`, `componentId`, `modelSearch`, `modelSource` or `modelUrl`, each validated. Heavier data sits in the client objects (`ConversationClient` handles, `WorkspaceRegistry`, `ProductStateClient` snapshot).
- Server link: only `application-client.js` calls `fetch` (grep found no `WebSocket`, `EventSource`, `XMLHttpRequest` or `sendBeacon` in `ui/`). Rules: session first; 8 requests at once (`:19`), 5 transport slots plus 1 control slot (`:605`), reads de-duplicated and capped at 4 active and 64 queued (`:20-21`); a 401 resets the session and retries a read once (`:923-929`); a 429 `ui.concurrent_limit` read is retried after 150, 300, 600 ms (`:859, 931-947`); JSON bodies and replies up to 8 MiB (`:22-23`); streams up to 2 MiB per event and 65,536 events (`:24-25`); default timeout 30 s, ceiling 15 min, component downloads and model loads 30 min, a chat turn 35 min (`:14-18`).
- Every client checks every answer: `validate*` functions require exact keys, types and sizes before a page may use the data (for example `validateSession` at `application-client.js:432`, `validateCapabilityCatalog` in `api-client.js`).
- Polling: besides `ProductStateClient`, there are page-specific polls: chat activity every few seconds while a turn is open (`conversation-client.js:1338, 1724`), the runtime-update monitor, the log dashboard (30 s refresh, `operations-view-model.js:903`), hosted-media jobs and pack downloads. Calls made by a timer carry `X-Agent-Rocko-Poll: 1` (`application-client.js:913`) so the server can log them as page polls.
- Generated files: `asr-choices.js`, `curation-unicode.js` and `vme-live-player.js` (headers name their generators; the first two say "do not edit").
- Hash routing: `#/workspace/tab`; the last route is kept in `localStorage` (`agent-rocko.last-route`, `app.js:475`) so a restart reopens where the person was.

## How the UI is served and shown

- Delivery: `_load_ui_bundle` (`served_ui.py:815`) reads `index.html` and every file named in `_UI_ASSET_SPECS` from the installed package folder `agent_rocko/ui` (via `importlib.resources`) once, when the server is created. Each must be at most 2 MiB (`MAX_UI_ASSET_BYTES`, `:142`; the largest, `app.js`, is 525 KB). A UI file edited on disk is not seen until the server process restarts. Only `/` (not `/index.html`) returns the page; only `/ui/<name>` returns a file. `HEAD` is refused with 405 (`:3171`).
- The allow-list is hand-written: 118 route entries, one per file other than `index.html`. A script check found it exactly matches the 118 files in the folder: no missing, no extra, no duplicates, route equal to `/ui/` plus the file name.
- Static files are only served when the listener is in loopback HTTP mode (`legacy_projection_enabled`, `served_ui.py:905`; the not-found answer for other modes is at `:2784-2788`). The optional network listener built in `cli.py:2996-3004` uses direct TLS and serves no UI.
- Caching and headers: every page and asset gets `Cache-Control: no-store`, a CSP (`default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'`), `Cross-Origin-Opener-Policy`, `Cross-Origin-Resource-Policy`, `Permissions-Policy: camera=(self), microphone=(self), geolocation=()`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` (`served_ui.py:474-489`). Every response closes its connection (`_send`, `:1056`); there is no compression and no ETag, so each start refetches about 2.2 MB.
- Extra response headers on every reply: `X-Agent-Rocko-Source-Revision` and `X-Agent-Rocko-Startup-Notice` (`served_ui.py:1057-1060`), read once at server start from the active-source and catalog-overlay files; `application-client.js:736-739` stores them for the debug report and notices.
- Windows window: `native/windows_host/src/main.c` is a generic "Portable Linux in a Box" host (its `README.md`) driven by an `app.json` whose `port` field (`main.c:444`) gives the app port. It creates a WebView2 window (`webview_create`, `main.c:1406`; a message box tells the person to install WebView2 if it fails), runs a launcher page that starts the app in the distro with `env AR_PORT=<port> AGENT_ROCKO_PUBLIC_INGRESS=127.0.0.1:<port> bash .../packaging/linux/start.sh` (`main.c:161`), checks health on `http://127.0.0.1:<port>/` (`main.c:1007`) and, when the guardian verified the image, a runtime-ready file (`main.c:1041-1047`), then navigates the same window to `http://127.0.0.1:<port>` (`main.c:574, 1070`). Start-up deadline 300 s, set by `AGENT_ROCKO_GUARDIAN_HEALTH_TIMEOUT_MS` between 1 s and 15 min (`main.c:1432-1439`). After navigation the page is a normal same-origin page on loopback; the host adds `window.closeApp` (`main.c:1475`) and `window.appStorage` (`native/windows_host/src/gui/storage.cpp:76`, browser-cache maintenance). Not verified: where AR's `app.json` lives and the guardian code that sets the environment.
- Other pages served by `served_ui.py` that are not in `ui/`: the small OAuth-callback page (`_connector_oauth_callback`, `:2715`, own CSP `default-src 'none'`).

## Line endings

Counted by bytes in Python: `\r\n` pairs (CRLF) and `\n` not preceded by `\r` (LF only). No file has a byte-order mark or a lone `\r`. Of 119 files: 82 are LF-only, 34 are CRLF-only and 3 mix both.

**This contradicts the orchestrator's note: `app.css` is not mixed in this checkout. It is 9,131 CRLF line ends and 0 LF-only.**

Files that mix both (these are the ones a tool that rewrites line endings will flatten):

| File | CRLF line ends | LF-only line ends | Notes |
|---|---|---|---|
| `app.js` | 11,060 | 1 | The single LF-only line is line 8410, the signature line `function conversationTurn(turn, remoteRequest = null, ...`. Everything else is CRLF. |
| `capsule-memory-panel.js` | 254 | 345 | Alternating runs of CRLF and LF from line 1 (for example CRLF 1-11, LF 12, CRLF 13-29, LF 30-71). |
| `vme-beat-tools.js` | 3 | 361 | Almost all LF; CRLF at line 69 and lines 302-303. |

CRLF-only files (count of CRLF line ends in brackets): `api-client.js` (194), `app.css` (9131), `application-client.js` (1092), `comfy-client.js` (1567), `comfy-placement.js` (83), `components-client.js` (1933), `conversation-client.js` (3040), `creative-workspaces.js` (6041), `endpoint-settings.js` (1013), `finish-workspace.js` (1425), `first-connection.js` (494), `governance-client.js` (663), `governance-workspaces.js` (1459), `host-storage-panel.js` (144), `lm-studio-workspace.js` (719), `media-library-controls.js` (37), `media-process-client.js` (1059), `model-workspaces.js` (5887), `omni-client.js` (1028), `orchestration-workflow-panel.js` (940), `orchestrator-workspaces.js` (2414), `pack-acquisition.js` (118), `product-state-client.js` (594), `rocko-brand.js` (2), `runtime-update-client.js` (108), `saved-chat-activity.js` (475), `setup-options.js` (493), `vme-client.js` (2074), `vme-creator-workspaces.js` (797), `vme-curve-editor.js` (136), `vme-json-snippets.js` (1790), `vme-json-studio.js` (175), `welcome-workspace.js` (210), `workspace-checkpoints.js` (546).

All other 82 files in `ui/` (including `index.html`) are LF-only; their LF count equals their line count.

For the three Python files in this share: `served_ui.py` is CRLF-only (3,372 CRLF, 0 LF), `first_party_ui.py` is CRLF-only (1,989, 0), `first_party_ui_probe.py` is LF-only (180 LF).

## Where its data lives at run time

- Served files: read from the installed package folder `agent_rocko/ui` at server start and kept in memory (`served_ui.py:818`). Disposable; replaced by a source update.
- `<AR_STATE_ROOT>/identity/first-party-ui.sqlite3`: the persistent UI owner identity (`first_party_ui.py:363-366`). Persistent; part of the installation's state, not a cache.
- Sessions, CSRF secret and replay records: in memory only, "restart-revoked" (`first_party_ui.py:404`). Gone at every restart; the page opens a new session by itself.
- Read once at server start, only to put notices in response headers: `<AR_STATE_ROOT>/application-updates/active.json`, `<AR_STATE_ROOT>/components/catalog-overlay.json` (`served_ui.py:870-889`), and `<AGENT_ROCKO_SOURCE_UPDATE_ROOT>/retained-differences.json` (`served_ui.py:894-897`). Default state root `/var/lib/agent-rocko` when `AR_STATE_ROOT` is unset (`served_ui.py:870`).
- In the browser (the host's WebView profile, per-browser convenience only, every read is wrapped in try/catch): `localStorage` keys include `agent-rocko.last-route` (`app.js:475`), `ar.sidebar` (`app.js:11016`), the old preference keys `agent-rocko.theme`, `.density`, `.motion`, `.show-welcome` (read at `app.js:11008-11015` and migrated to server settings by `settings-client.js:681`), `agent-rocko.standing-mode.<agent>` (`conversation-client.js:29`), `agent-rocko.debug-incidents.v1` (`debug-report.js`), `agent-rocko.vme.json-drafts.v1` (`vme-json-studio.js`), `agent-rocko.vme.pending-media-upload.v1` and `.pending-subtitles.v1` (`project-workspaces.js:206-207`), `agent-rocko.speech.last-operation.v1` and `.last-transcription.v1` (`creative-workspaces.js`), `agent-rocko.models.last-inference-team-adoption-id` (`model-workspaces.js`), plus recent-agent and Canvas-split values (`agent-picker.js`, `chat-canvas.js`; exact keys not checked). `sessionStorage` holds runtime-update notices (`app.js:403`) and pending component-install identities (`app.js:3920-3940`, `pack-acquisition.js:18`). The list is not exhaustive. The cookie is `agent_rocko_ui_session`, `Path=/api/ui`.
- Real preferences (theme, density, motion, welcome) live on the server under the Settings scopes `app:agent-rocko` and `user:user` (`app.js:369-370`).
- Windows host: its WebView cache is owned by the host and cleared through `window.appStorage` ("webview-cache" category; `host-storage-panel.js:87`).

## Settings and switches

- Where the UI is served: `--host`/`--port`, default `127.0.0.1:10190` (`product_registry.py:19-20`); the UI is served only in `loopback_http` ingress mode (`served_ui.py:905`). `AR_STATE_ROOT` (`served_ui.py:870`), `AGENT_ROCKO_SOURCE_UPDATE_ROOT` (`:894`), `AGENT_ROCKO_COPY_DISTRO` (`:950`, a portable-copy identity, must match `linbox-Agent_Rocko...`), `AR_BUILD_ID` (`cli.py:2988`, gives the server its build and instance identity).
- Page-poll logging: `AR_LOG_PAGE_POLL_ROWS` = `own_log`, `sampled` (default) or `off` (`cli.py:813, 843`); read at start, a change applies on restart. The server (not the header) decides which marked reads count as polls (`cli.py:819`).
- Server limits for UI traffic (fixed numbers): `MAX_UI_ASSET_BYTES` 2 MiB, `MAX_INGRESS_HANDLER_THREADS` 64, `INGRESS_CONNECTION_TIMEOUT_SECONDS` 30, `INGRESS_REQUEST_QUEUE_SIZE` 128, `STREAM_HEARTBEAT_SECONDS` 15 (`served_ui.py:142-156`); session limits in `FirstPartyUiLimits` (`first_party_ui.py:201-220`): 30 min idle, 8 h lifetime, 32 sessions, 8 concurrent requests, 240 requests and 64 MiB per minute, 2,400 uploads and 12 GiB upload bytes per minute.
- Browser limits (fixed numbers): `application-client.js:13-26` (listed in "How the UI is put together").
- Host: `AGENT_ROCKO_GUARDIAN_HEALTH_TIMEOUT_MS` (`main.c:1433`), `AGENT_ROCKO_EXPECTED_BUILD_ID` (`main.c:173`).
- Person-facing: Settings > Appearance chooses one of nine themes (Rocko Midnight, Rocko Mono, Daylight Paper, High Contrast, Aurora Signal, Deep Ocean, Electric Plum, Warm Ember, Studio Sand; `app.js:261`), density (comfortable or compact), motion (full or reduced), sidebar (expanded or collapsed) and whether Welcome shows.

## Tests

- `tests/ui/` (node tests): 182 files. 175 are `*.test.mjs` (about 1,431 `test(...)` calls, written for Node's built-in `node:test` and `node:assert/strict`); 7 are fixtures in `tests/ui/fixtures/` (3 JSON, 4 `.mjs`). They import modules straight from `../../src/agent_rocko/ui/`. 29 of the test files read `app.js` as plain text and cut functions out by name (for example `service-readiness.test.mjs` uses `vm`), because `app.js` exports nothing and cannot be imported. I found no runner script or `package.json`; how they are run (`node --test`) is not recorded in the files I looked at.
- `tests/browser/`: 26 files. 20 `qualify_*.py` and 2 helper scripts (`seed_media_library.py`, `rebind_live_routing_policy.py`) that drive a real browser with Playwright against a live server on port 10190 (full UI replay, conversation and Work slice, Operations core, Models install and runtime views, browser state phases 1 and 2, native full UI, several live-model scripts), `README.md` (replay instructions), `launch_native_ui_profile.ps1`, `ui_language_policy.mjs`, and one stale `.pyc`. These are replay gates, not unit tests.
- Python tests of the Python side: `tests/foundation/test_served_ui.py` (39 test functions), `test_first_party_ui.py` (28), `test_first_party_ui_cancel.py` (5), `test_first_party_ui_owner.py` (8), `test_first_party_ui_shutdown_quota.py` (3), `test_model_load_ui_deadline.py` and `test_ui1_one_count_per_request.py` (by name). `tests/packaging/test_ui_module_dependencies.py` (1 test) and `src/agent_rocko/self_build_tests/test_ui_asset_imports.py` (3 tests) both check that every JS import has a served route. `tests/foundation/test_ui_control_transfer_ledger.py` checks a donor-surface ledger (`config/migration/ui-control-transfer-ledger.json`), not the UI code itself.

## Things that looked off

1. The orchestrator's note that `app.css` mixes CRLF and LF is wrong for this checkout: `src/agent_rocko/ui/app.css` is pure CRLF (confirmed by byte count, one run of 9,131 CRLF lines). The mixed files are `app.js` (one LF line at 8410), `capsule-memory-panel.js` and `vme-beat-tools.js` (confirmed; see "Line endings"). A tool that normalizes line endings will make large diffs in the first three.
2. Browser limits duplicate server limits with no shared source (confirmed): the 30 s default, 15 min ceiling, 30 min download and model-load allowances, 35 min chat turn and 8 concurrent requests are in `application-client.js:14-19` and again in `FirstPartyUiLimits` (`first_party_ui.py:205-213`). Changing one side only gives silent disagreement. Many other limits are fixed numbers in the transport (`:19-25`, `:605`, `:632`).
3. Two inline `style` attributes are set with `setAttribute("style", ...)`: `governance-workspaces.js:1238` and `model-workspaces.js:2238`. The CSP has `style-src 'self'` without `'unsafe-inline'` (`served_ui.py:478`), so a browser should refuse them (suspected: I did not run a browser; from how CSP treats style attributes). The effect would be that those two boxes lose their wrapping and scrolling.
4. The duplicate-header guard in `served_ui.py:1334-1354` (`_first_party_request`) does not list `x-agent-rocko-poll`, while `first_party_ui.py:167` lists it among the security headers (confirmed that the lists differ). Effect looks small (the header only marks log rows).
5. `app.js` is 11,062 lines and 525 KB and holds 19 pages, including the 1,770-line chat view and the 1,650-line Media Library (confirmed). It has no exports, so 29 test files copy function text out of it by name; renaming a function can break a test without any import error (suspected for the failure mode; the text-reading is confirmed).
6. Small DOM helpers are re-defined in 32 files with different argument orders: `element(tag, className, text)` in `app.js:412` but `el(tag, text, className)` in `server-access-panel.js:3` and `canvas-managed-preview.js:15` (confirmed for these three; the other 29 not compared). Easy to swap text and class by mistake.
7. `_UI_ASSET_SPECS` must be edited by hand for every new UI file (118 entries, `served_ui.py:169-473`). A forgotten entry gives a 404 and a broken page. Two separate tests guard it (`tests/packaging/test_ui_module_dependencies.py`, `self_build_tests/test_ui_asset_imports.py`), which duplicate each other (confirmed). Today the list matches the folder exactly.
8. `tests/browser/README.md:338` says the full-UI replay "visits all 53 declared workspace/tab routes"; `NAVIGATION` now has 57 (confirmed by count). The README is stale.
9. `setup-options.js:13-19` hard-codes the reasoning-level names per CLI (`minimal ... ultra` for Codex, `low ... max` for Claude, `low ... xhigh` for Grok) and the CLI account names (`:7`), used when the server reports none (confirmed). These can drift from what the CLIs offer.
10. The UI session is issued all 45 scopes in `FIRST_PARTY_UI_INITIAL_SCOPES` (`first_party_ui.py:96-142`), including `system:shutdown` and `self-build:manage` (confirmed). Protection is loopback peer, Host, marker, same-origin, cookie and CSRF checks; that is by design, but it means any script running in the page can do everything the UI can.
11. Static delivery has no caching or compression: `Cache-Control: no-store` and `Connection: close` on every file, about 2.2 MB per start (confirmed). Harmless on loopback, but each reload is a full refetch.
12. `first_party_ui_probe.py` is described as qualification-only and I found callers only in two tests (`tests/packaging/test_portable_contract.py`, `tests/foundation/test_versioned_query_transport.py`). I could not search `packaging/` (search guard), so a packaging caller is not ruled out (not verified).
