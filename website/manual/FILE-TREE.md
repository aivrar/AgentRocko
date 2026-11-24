# File tree for the manual writer

Paths under the Tester release are relative to `E:\AgentRocko\shadow_auditor\AgentRocko-Tester`. Paths under the main tree are relative to `E:\AgentRocko`. Open a file when a chapter names it. Do not walk these trees from the root looking for "interesting" files.

## Read this first

```
AgentRocko-Tester/
  START HERE.txt                 first-run prose; port line is stale, see instance.ini
  instance.ini                   this copy: name, port 10191, distro linbox-Agent_Rocko_Tester
  app.json                       window size 1440x900, product default port 10190
  config/product/agent-rocko.json
                                 service agent_rocko, release 0.1.0, CPython 3.14.7, loopback
  src/agent_rocko/ui/app.js      NAVIGATION (lines 60–244) and the renderer map (from ~10213)
  src/agent_rocko/ui/index.html  single module entry: /ui/app.js
```

The UI is vanilla JS modules. There is no separate router package. `index.html` loads `app.js`, and `app.js` lazy-imports the heavy workspaces.

## UI, by page family

All of these live in `src/agent_rocko/ui/`.

```
Shell and clients used by many pages
  app.js  app.css  index.html  rocko-brand.js  secondary-tab-visibility.js
  application-client.js  product-state-client.js  api-client.js
  artifact-client.js  components-client.js  settings-client.js
  conversation-client.js  orchestrator-client.js  operations-client.js
  canvas-client.js  governance-client.js
  poll-scheduler.js  connection-notice.js  curation-unicode.js  debug-report.js

Welcome, Home, settings shell
  welcome-workspace.js  first-connection.js  setup-options.js  setup-hardware.js
  setup-chat-bridge.js
  settings-workspaces.js  runtime-update-client.js  runtime-update-panel.js
  host-storage-panel.js  server-access-panel.js  self-build-readiness.js

Chat and Canvas
  canvas-workspace.js  canvas-browser-tools.js  chat-canvas.js  chat-markdown.js
  chat-artifact-actions.js  workspace-registry.js
  orchestrator-workspaces.js  governance-workspaces.js
  agent-profile-panel.js  capsule-memory-panel.js
  execution-history-panel.js  execution-grant-panel.js
  skill-candidate-panel.js  workspace-checkpoints.js  workspace-task-permissions.js
  saved-chat-activity.js  workflow-directory-panel.js
  orchestration-workflow-panel.js  orchestration-run-panel.js

Work and Operations
  work-operations-workspaces.js  work-view-model.js  operations-view-model.js
  operations-client.js

Create
  creative-workspaces.js  finish-workspace.js  creator-production-panel.js
  hosted-media-panel.js  media-process-client.js  media-operation-inputs.js
  tts-client.js  tts-voice-batch.js  tts-whisper-panel.js  tts-worker-panel.js
  omni-client.js
  comfy-client.js  comfy-placement.js  comfy-preview-panel.js
  comfy-requirements-panel.js  comfy-extensions-panel.js
  comfy-extension-search.js  comfy-extension-preparations.js
  comfy-extension-publications.js  comfy-model-search.js
  workflow-recovery-controls.js

Media
  media-library-controls.js  media-library-view-model.js
  (library, player, and lineage markup are functions in app.js)

Projects / video editor
  project-workspaces.js  vme-client.js  vme-creator-workspaces.js
  vme-layers.js  vme-timeline-edits.js  vme-edit-modes.js
  vme-effect-clipboard.js  vme-live-player.js  vme-live-preview.js
  vme-curve-editor.js  vme-motion-presets.js  vme-text-style.js
  vme-beat-tools.js  vme-speech-panel.js  vme-media-placement.js
  vme-project-import.js  vme-json-studio.js  vme-json-snippets.js

Models
  model-workspaces.js  lm-studio-workspace.js  model-route-selection-panel.js
  endpoint-settings.js  endpoint-key-intake.js  connector-accounts.js
  pack-acquisition.js  isolated-build-options.js
```

`inventory/ui-modules.json` lists every UI file with its size and exported names. Harvested controls for each route are in `controls/`. Wiring the harvest cannot see is in [WRITER-FACTS.md](WRITER-FACTS.md).

## Product catalogs (the library chapter)

```
config/product/
  optional-components.json       62 components + 14 shared dependency groups
  application-services.json      71 capabilities, 73 routes
  omni-engines.json              12 engines
  tts-engine-lock-status.json    20 engine ids
  inference-fleet-presets.json   19 presets
  inference-team-specs.json      4 team specs
  published-skill-routes.json    empty assignments
  private-workers.json           worker authority and the public port
  component-packs/               39 pack manifests
  component-locks/               14 native lock files
  python-wheels/                 33 wheels shipped for optional installs
  harness-library/               agent tool/behavior source (116 + 42 + 31 files)
  api-examples-v1.json
  remote-ingress.json
  retained-data-formats.json
  shared-python-graph.json
  vme-ffmpeg-runtime-lock.json
  vme-optional-dependencies.json
  donor-source/                  upstream notes kept with the product; use when a
                                 control's behavior is inherited and the AR file
                                 only points at it
contracts/
  product/                       122 JSON schemas, including the OpenAPI document
  spine/                         identities for sessions, jobs, artifacts, leases
  foundation/                    resource admission, budget, lease, observation
```

Extracted rows are in `inventory/optional-components.json`, `inventory/capabilities.json`, `inventory/omni-engines.json`, `inventory/tts-engine-locks.json`, `inventory/inference-presets.json`, and `inventory/packs-locks-wheels.json`.

## Python the pages call

`src/agent_rocko/` is 565 Python files. Read the module that owns the action, not the directory.

| If the page… | Open these first |
| --- | --- |
| Talks to the service catalog | `application_services.py`, `application_service_http.py`, `served_ui.py`, `product_state.py` |
| Runs Chat | `orchestrator_fabric.py`, `conversation_authority.py`, `model_harness_runtime.py`, `mediated_tool_registry.py`, `mediated_tool_execution.py` |
| Approves a tool or a workspace edit | `task_execution_authorization.py`, `task_workspace_authorization.py`, `git_publication_authority.py` |
| Uses the browser tool | `browser_control.py`, `browser_snapshots.py`, `browser_capture.py`, `browser_recipes.py` |
| Loads or routes a model | `model_provider.py`, `model_route_selection.py`, `inference_model_fleet.py`, `endpoint_configuration.py`, `lm_studio.py`, `native_cli_provider.py` |
| Installs a component | `optional_components.py`, `component_packs.py`, `component_transaction.py`, `native_component_product.py` |
| Speaks or transcribes | `tts_application_services.py` and the `tts_*.py` neighbors; engine code in `engines/tts_server/server/` |
| Generates with Omni | `omni_application_services.py`, `omni_engine_catalog.py`, `omni_generic_generation.py`; workers in `engines/omni/server/` |
| Runs Comfy | `comfy_application_services.py`, `comfy_workflow_runtime.py`, `comfy_symbolic_compiler.py`, `comfy_extensions.py` |
| Edits video | `vme_application_services.py`, `vme_project_store.py`, `vme_render_runtime.py`, `vme_ffmpeg_compiler.py`, `src/vme_core/` |
| Finishes audio | `finished_media_runtime.py`, `media_audio_application_services.py`, `src/tts_audio_core/` |
| Builds music in-process | `src/audiogen/` (recipes under `recipes/midi`, `recipes/numpy`, `recipes/sfx`) |
| Schedules work | `durable_schedule_dispatcher.py`, `orchestration_workflow.py` |
| Updates the app | `application_source_update.py`, `native_runtime_update.py`, `installed_product_replacement.py` |

`src/audiogen/` is 84 Python files: theory, MIDI, pattern engines, synth voices, and named recipes. The exposing control is Soundtrack Composer on `#/create/audio`, through `vme_audio_generation.py`. Recipe rows are `inventory/audiogen-recipes.json`. Package file names are also in `inventory/source-packages.json`.

`engines/comfy/upstream/` is upstream ComfyUI (about 755 files). Document AR's workflow page and the bridge. Do not write a node encyclopedia from upstream.

`engines/tts_server/` includes a donor static UI. The product UI is `src/agent_rocko/ui`. Use the donor tree only to explain an engine control that the AR speech page still exposes.

## Native and packaging

```
native/windows_guardian/     Rust guardian, startup and recovery
native/windows_host/         C/C++ WebView2 host, WSL launch, README
packaging/linux/start.sh     what the distro runs; read, do not execute
packaging/linux/setup.sh
packaging/windows/           host build scripts
Create another copy.cmd      new folder, name, and port
release-info/                build receipts for this snapshot
```

Mention these in chapter 00 and chapter 13. They are not pages.

## Main tree, when the release is silent

```
E:\AgentRocko\
  DIRECTORY-GUIDE.md
  docs\README.md
  docs\WORKSPACE-NAVIGATION.md
  docs\decisions\              architecture decisions; check the date
  appendices\                  donor inventories (routes, TTS, Omni, VME, harness)
  tests\                       behavior tests; pick a file from inventory/tests-index.json ([TESTS.md](TESTS.md))
  src\agent_rocko\ui\          same navigation text as the Tester on 2026-10-20
  shadow_auditor\01_APP_MAP.md
  shadow_auditor\02_UI_SECTION_MAP.md
  shadow_auditor\03_SERVICE_ROUTE_MAP.md
  shadow_auditor\05_COMPONENTS_AND_VERIFICATION_MAP.md
```

The `shadow_auditor\01`–`05` maps are a 2026-10-05 reconnaissance. They still name the same 57 tabs. Their component count and some Omni modality lists are older than `config/product` in the Tester release. After they help you find a subsystem, switch back to the Tester file.

`docs\reports\` is more than a thousand historical reports. Search it by feature name only after the code and the catalog disagree, and quote the report's date.

## Leave closed

| Path | Why |
| --- | --- |
| `cache\`, especially `cache\EBWebView\` | WebView2 profile, not product behavior |
| `storage\models.vhdx` and `guardian-state\wsl-generations\` | Live disks. Large, and not documentation |
| `linux\rootfs.tar.gz` | The image itself. Describe it from `START HERE.txt` and the receipts |
| `config\product\python-wheels\*.whl` | Install payloads. The filename list in the inventory is enough |
| `config\product\component-pack-assets\` | Blobs for packs. Use the pack JSON |
| `config\product\native-artifacts\` | Packed native archives |
| `build\`, `releases\`, `logs\` on the main tree | Generated output and old portables |
| `website\` | Separate site |
| `free-ai-keys.env`, any vault, `website\.env` | Secrets |
| `shadow_auditor\audits\` and dated audit folders | Evidence piles for old reviews, not the manual's source |

## File counts that bound the work

Taken from the Tester tree on 2026-10-20:

| Surface | Count |
| --- | --- |
| UI modules in `src/agent_rocko/ui/` | 102 files (100 JS, `app.css`, `index.html`) |
| Navigation groups / sections / tabs | 3 / 11 / 57, all present in `MOUNTED_WORKSPACE_RENDERERS` |
| Python in `src/agent_rocko` | 565 |
| Python in `src/audiogen` | 84 |
| `src/vme_core` | 7 Python files plus `contracts/render_contract.v2.json` |
| `src/tts_audio_core` | 3 Python files |
| Optional components | 62 (61 catalog-qualified, `tts.vits` pending) |
| Shared dependency groups | 14 (13 qualified, `system.native-build` pending) |
| Application-service capabilities | 71, with 73 routes |
| Omni engines | 12 |
| Speech lock entries | 20 |
| Inference fleet presets | 19 |
| Component pack manifests | 39 |
| Component lock files | 14 |
| Shipped wheels | 33 |
| Product JSON schemas | 122 |
