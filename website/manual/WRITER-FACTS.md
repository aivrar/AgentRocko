# Confirmed facts for the manual writer

Read this before pass 2. It closes the questions the map used to leave open. Dates are 2026-10-20, Tester release, unless a line names the main tree.

`controls/` is the control harvest. `inventory/` is the catalog harvest. This file is the wiring the harvest cannot see, because some labels are built from variables, ternaries, or arrays.

## How to use `controls/`

Each file is one chapter family:

| File | Routes |
| --- | --- |
| `controls/01-start.md` | Welcome, Home |
| `controls/02-chat.md` | Chat tabs and their panels |
| `controls/03-work.md` | Work |
| `controls/04-create.md` | Create, including Music & Audio's local tabs and Finish |
| `controls/05-media.md` | Media |
| `controls/06-projects.md` | Projects, video inspectors, video tool panels |
| `controls/07-models.md` | Models, including Capacity |
| `controls/08-operations.md` | Operations |
| `controls/09-api-settings.md` | API and Settings |

A bullet is a string the named function writes into the page. Open that function at the listed line only when you need the behavior, the disabled reason, or a label the harvest missed. Do not walk the UI tree looking for a second copy of a button that is already listed.

The harvest misses labels that are not string literals:

- Ternary button text, such as Hide Welcome / Show Welcome.
- Template-string verbs, such as the Omni primary button.
- Labels stored in an array and applied in a loop, such as Home's quick links and the Soundtrack Composer's mix sliders.
- Text assigned to an existing node (`textContent = ...`) after creation.

Those cases are written out below. If a control is in neither `controls/` nor this file, open the renderer and add it. Do not invent it.

`#/projects/video tools` still reports `createVmeLivePlayer` as missing from the span harvest. The function is `createVmeLivePlayer` in `vme-live-player.js` line 21. It binds a preview root by `data-vme-player` ids. It does not call `button()` or `node()`, so an empty harvest is expected. Describe the player from that file, not from a control list.

Regenerate with `python tools/extract_writer_surface.py`. It only reads source. It does not start the app.

## Home and Welcome

`#/home/overview`, `renderHome` in `app.js` line 1094.

Quick links, in order. The first is the primary button:

| Label | Route |
| --- | --- |
| Start chatting | `#/chat/conversation` |
| Connect a model | `#/models/connect` |
| View work | `#/work/active` |
| System status | `#/operations/overview` |

Hero heading: "What would you like to do?" Metric cards: Product state, Active work, Orchestrators, Artifacts. The region label is "Current Agent Rocko state".

Welcome buttons are in `controls/01-start.md`: Choose a connection, Open Chat, Let Rocko guide my setup, Check again, Choose another way, Hide Welcome.

## Settings: four durable keys

Source: `src/agent_rocko/settings_contracts.py`, `INITIAL_SETTING_DEFINITIONS`. Extract: `inventory/settings-keys.json`.

| Key | Control the person sees | Values | Default |
| --- | --- | --- | --- |
| `general.show_welcome` | Settings → General. Button is "Hide Welcome" when the guide is visible and "Show Welcome" when it is hidden. `aria-pressed` follows visibility. "Open Welcome" appears only while the guide is visible. | boolean | true |
| `appearance.theme` | Settings → Appearance theme cards | `midnight`, `mono`, `daylight`, `contrast`, `aurora`, `ocean`, `plum`, `ember`, `sand` | `midnight` |
| `appearance.density` | Comfortable / Compact | `comfortable`, `compact` | `comfortable` |
| `appearance.motion` | The buttons say Restrained and Reduced. The stored values are `full` and `reduced`. | `full`, `reduced` | `full` |

Theme card names, from `THEMES` in `app.js`: Rocko Midnight, Rocko Mono, Daylight Paper, High Contrast, Aurora Signal, Deep Ocean, Electric Plum, Warm Ember, Studio Sand. Reset appearance writes midnight, comfortable, and full, and the confirmation copy says "Appearance reset to Rocko Midnight."

General's navigation promise mentions notifications, language, and resettable defaults. The renderer does not. The page is the Welcome guide plus a scope panel: kicker "STARTUP & NAVIGATION", heading "Welcome guide", then "One settings home, with explicit scope". Effective scopes shown: `app:agent-rocko → user:user`. The toggle stays disabled until `settingsReady` and while a save is in flight.

Intelligence, Creation, System, and Advanced do not declare more durable keys. `settings-workspaces.js` `PAGE_CONFIGS` says reusable defaults appear on those pages only when AR declares a durable scoped setting. What they actually render:

- A directory of links. The links change workspace only. They do not start a model, install a component, run a creator, mutate a project, or change server state.
- Intelligence also mounts the Accounts panel (`connector-accounts.js`) and filters the capability and component catalogs with `INTELLIGENCE_TERMS`.
- Creation filters with `CREATION_TERMS`. Per-job creator fields stay on Create and Projects.
- System mounts `createRuntimeUpdatePanel` and a system-truth panel (component updates, telemetry storage, harness storage).
- Advanced shows contract, compatibility, and diagnostics panels plus the full public capability catalog. It does not show private worker ports.
- Every one of these four pages has Refresh, a loading state, and "The authoritative snapshot could not be read" with Retry.

Storage panels are not a Settings tab. `renderMediaLibrary` in `app.js` (the call is at line 6824) appends `createSpeechCachePanel`, `createHostStoragePanel`, and `createArtifactBudgetPanel` to the Library page. `controls/09-api-settings.md` harvested those functions under `#/settings/storage` so the labels would not be lost. Write them in the Media Library chapter. Host-storage buttons include "Review cache cleanup" and "Clear browser cache" under "Desktop browser cache".

`createServerAccessPanel` is mounted on `#/api/server` and, in clients mode, on the API Clients snapshot. It is not a Settings page. Clients also has a button "Security settings" that navigates to `#/settings/system`.

Self-build readiness is used from Govern (`governance-workspaces.js` imports `self-build-readiness.js`), not as its own Settings screen.

## Music & Audio and audiogen

`#/create/audio` is one route with four local tabs, from `createAudioSuiteRenderer` in `creative-workspaces.js` line 5487:

| Local tab | Renderer |
| --- | --- |
| AI Engines | `createOmniRenderer` family `audio` |
| Soundtrack Composer | `vme-creator-workspaces.js` `createAudioComposerRenderer` line 349 |
| Beat Analysis | `createBeatRenderer` line 558 |
| Project Transcription | `createTranscriptionRenderer` line 707 |

Audiogen is not imported by any UI file. The path is:

`#/create/audio` → Soundtrack Composer → `vmeClient.audioCapabilities` / `audioStyles` / `previewAudio` / `audioAction` → capability `vme.audio` → `vme_audio_generation.py` → `import audiogen`.

The producer stamp on a generated artifact is `agent-rocko.vme.audiogen`. `vme_audio_generation.py` `styles()` returns every entry in `audiogen.RECIPES`, with `execution_status` `ready_when_shared_media_graph_installed` for numpy and `blocked_pending_fluidsynth_and_soundfont_qualification` for fluidsynth. If the managed FluidSynth renderer verifies, fluidsynth rows flip to `ready_managed_fluidsynth`. The Soundtrack Composer dropdown is that list, not a hand-copied subset.

`inventory/audiogen-recipes.json` holds the 38 recipes written as a static `Recipe(...)`. One more family is built in a loop and is absent from that JSON: `recipes/numpy/thumpr_symbolic.py` registers one numpy recipe per genre in `src/audiogen/data/thumpr-local-symbolic-model.json`, skipping the duplicate genre `afro`. The model has 14 genres, so 13 styles are registered. Ids are `thumpr_` plus the slug (`hip-hop` becomes `thumpr_hip_hop`). Display names are `Thumpr ` plus the name in `GENRE_META` in `src/audiogen/thumpr_symbolic.py`: Hip-Hop, House, Techno, Rock, Metal, Lo-Fi, Trap, Drum & Bass, Funk, Reggaeton, Afrobeat, Jazz, Ambient. They stay on the numpy path. No Thumpr runtime is imported.

`_normalized_plan` accepts a numpy backend always. A fluidsynth recipe raises `vme.audio.backend_not_qualified` ("FluidSynth generation awaits the qualified shared binary and SoundFont") unless `allow_fluidsynth` is true. That flag is true only when `self.fluidsynth_renderer is not None`, and random selection can turn it back off. The UI must not say a MIDI style plays just because it is listed. Numpy styles are the path that does not wait on FluidSynth. Components: `vme.audio.fluidsynth`, `vme.audio.soundfont`.

Soundtrack Composer, beyond the harvest:

- Heading "Soundtrack Composer". Subtitle "Compose music and sound effects, then listen in Media."
- Choose music: Pick a style / Match a mood.
- Style options come from the service (`name`, kind Music or Sound effect).
- Duration 1–600 seconds. Tempo optional, 20–320 BPM. Seed blank means 0. New seed fills a random uint32.
- Mix preset values: `balanced`, `bass_forward`, `melody_forward`, `soft_bed`, `punchy`. The select shows the underscores as spaces.
- Match a mood adds Family (All families, electronic, ambient, cinematic, acoustic, world, jazz, classical) and Mood, Energy, Brightness, each 0–1.
- Mix finishing fields, always shown: Bass presence, Lead focus, Drum punch, Pad space (0–1), Master gain (dB) from −6 to 3.
- Check composition runs preflight. Generate audio stays disabled until that check matches the current form. If the form changes, the error is "The composition changed. Check it again before generation."
- After a job: Refresh status, Recover (only when the operation state is `indeterminate`), Open audio → `#/media/player` with the artifact id.
- Loading copy: "Reading VME audio recipes…". Failure copy: "VME audio is unavailable."

AI Engines on this route is the Omni audio family, not audiogen. See the filter below.

## Omni family filter and the primary verb

`filterOmniEngines` in `creative-workspaces.js` line 535:

- `text`: modalities are exactly `["text"]` and operation modes include `chat`. That is AnyGPT on `#/create/text`.
- `visual`: any modality in `image` or `video`. Image & Video.
- `audio`: any modality in `audio`, `music`, or `speech`. Music & Audio → AI Engines.

Current catalog modalities are audio, text, and image (no engine lists `video` or `music` as its own modality). Image engines land on Image & Video. Audio engines land on AI Engines. `minicpm_o` is audio + image + text, so it matches both visual and audio. The visual renderer also says: "MiniCPM-o currently offers image and audio input in Chat, plus Speech output. Video input is unavailable."

The primary button is one control whose label changes (`creative-workspaces.js` lines 3775–3777):

| Condition | Label |
| --- | --- |
| mode `chat` | Chat |
| mode `speech` | Create speech |
| audio family and the operation is text-only | Run analysis / planning |
| mode `vae_encode` | Encode audio |
| family `text` | Run text |
| visual family | Create media |
| otherwise | Create audio |

Shared Omni actions that do appear as literals are in `controls/04-create.md` (Check request, worker controls, Startup LoRA where that engine offers it). Engine rows show install state from the component catalog, including "Not installed" when that string is a literal in the renderer. Do not treat catalog `deferred` as "the button is hidden." The button is there. The catalog confidence is a separate sentence.

## Inference teams live on Capacity

Not a Settings page and not a Chat tab. `#/models/capacity`, inside `createCapacityRenderer`, function `renderTeamControls` at `model-workspaces.js` line 2966.

Copy on the panel: "Review is no-effect; Apply creates only the logical team and its owned capsules. It never downloads, installs, starts, or takes ownership of the model route."

Controls:

| Control | Effect |
| --- | --- |
| Team specification | Selects a catalog spec. Empty state: "No reusable team specifications". |
| Team name | 1–64 characters. Placeholder "Local quality team". |
| Admission class | Batch, Interactive, or Recovery. Planning only. |
| Seats | Per role, bounded by that role's min and max. |
| Existing model route | Only routes that declare the role. Disabled with "No compatible existing route" when none exist. |
| Review team adoption | Calls `teamPlan`. Disabled until every role has a route. Busy label "Reviewing...". |
| I reviewed this exact team plan | Checkbox. Shown only when the plan says apply is available. |
| Apply reviewed team | Calls `teamApply`. Disabled until the checkbox is set. Busy label "Applying...". |
| Existing adoption ID / Read exact adoption | `teamStatus`. Busy label "Reading...". Copy: a stored id is only a pointer; read never recreates a missing team. |

Client: `model-workspaces.js` `teamCatalog`, `teamPlan`, `teamApply`, `teamStatus`, `teamRelease` on `MODEL_FLEET_PATH` with actions `team_catalog`, `team_plan`, `team_apply`, `team_status`, `team_release`. `team_apply` and `team_release` send `confirmed: true`. `team_apply` also sends `reviewed_plan_sha256`.

Mediated tool: capability `models.fleet` is mixed. Read projection `application.models.fleet` includes `team_catalog`, `team_plan`, `team_status`. Effect projection `application.models.fleet.effects` includes `team_apply` and `team_release` and requires exact user approval. See the tool section.

Fleet preset cards (display name, description, qualification, installation, "Starts a model: No") render inside `createLibraryRenderer`, so they belong on `#/models/library`, not on Capacity.

Four specs. Seat triples are min / default / max. Full rows: `inventory/inference-teams.json`. All four use topology `review_gated_star`, completion authority `conductor`, and `reviewer_independence_required: true`.

| Id | Display name | Max parallel | Roles |
| --- | --- | --- | --- |
| `general.quality-gated` | General quality-gated team | 4 | conductor 1/1/1 coordinator; workers 1/2/8; verifier 1/1/2 independent; reviewer 1/1/2 independent |
| `coding.parallel-review` | Parallel coding and review team | 6 | conductor 1/1/1; coders 1/3/12; verifier 1/1/2 independent; reviewer 1/1/3 independent |
| `research.parallel-review` | Parallel research and review team | 5 | conductor 1/1/1; researchers 1/2/8; browser 1/1/3; reviewer 1/1/2 independent. No verifier role. |
| `creator.multimodal-review` | Multimodal creator and review team | 5 | conductor 1/1/1; media 1/1/4; speech 1/1/2 (kind `media`); timeline 1/1/2 (kind `media`); reviewer 1/1/2 independent |

Role kinds the catalog allows, including kinds no current spec uses: orchestrator, planner, worker, coder, researcher, reviewer, browser, media, auxiliary, verification.

## Video editor: one route, panels versus commands

`#/projects/video` is `createVideoEditorRenderer` in `project-workspaces.js`. Inspectors harvested beside it are in `controls/06-projects.md` under `#/projects/video inspectors`: subtitle transcription, light flash, texture, key color, clip fade, clip transform, effect animation, manual beat, background beat, background, beat, track beat.

Tool panels in the same file, under `#/projects/video tools`:

| Module | Function | What the harvest already lists |
| --- | --- | --- |
| `vme-beat-tools.js` | `createBeatToolsPanel` | Beat source, BPM, Offset, Beats per bar, Beats, Every, Min. strength, Timing shift, Limit, Montage clip, Layer. Heading "Beat tools". |
| `vme-speech-panel.js` | `createTimelineSpeechPanel` | Load model options, Save as project defaults, Review batch, Saved batches, Start batch |
| `vme-text-style.js` | `createTextStyleInspector` | Text inspector |
| `vme-curve-editor.js` | `createClipCurveEditor` | Curve editor |
| `vme-motion-presets.js` | `createMotionPresetPanel` | Motion presets |
| `vme-json-studio.js` | `createProjectJsonStudio` | JSON studio |
| `vme-effect-clipboard.js` | `createEffectClipboardRow` | Copy / paste row |
| `vme-project-import.js` | `createDonorProjectImport`, `createDonorRelinkPanel` | Donor import and relink |
| `vme-live-preview.js` | `mountLivePreview` | Preview mount |
| `vme-live-player.js` | `createVmeLivePlayer` | No literal buttons. See the note at the top. |

These files export commands, not a second screen. Describe the gesture in the editor chapter and name the command. Do not add a route:

- `vme-layers.js`: add, move, duplicate, delete, mix, mute, volume.
- `vme-timeline-edits.js`: trim, split, delete, nudge, snap.
- `vme-edit-modes.js`: free, insert, ripple, overwrite, group move.
- `vme-media-placement.js`: `mediaPlacementCommand`. Not a mounted tab.

Audio Edit & Finish is `#/create/finish`. The shell is `createFinishWorkspaceRenderer`. The controls live in `createFinishEditor`, `createAudioEditor`, `createTypedTransforms`, `createExpertTransforms`, and `createCompositionEditor`, all harvested into `controls/04-create.md`.

## Chat, Work, Install, Observe

The shell function is often only the loading state. The harvest follows the sibling that paints the screen:

| Route | Also harvested |
| --- | --- |
| `#/chat/conversation` | `renderConversationFoundation`, `mountConversationHandle`, `orchestratorSelector` |
| `#/work/active` | `renderWorkActiveSnapshot`, `renderOperationDetailPanel` (cancel review: "Review cancel", "Cancel reviewed operation") |
| `#/work/inbox` | `renderWorkInboxSnapshot` |
| `#/models/install` | `renderModelsInstallSnapshot`, `renderComponentManagement`, `renderComponentOfferDetail` |
| `#/models/routes` | `renderModelsRoutesSnapshot` |
| `#/operations/observe` | snapshot plus worker, components, routes, broker, and host cards |
| `#/operations/investigate` | `renderOperationsLogsSnapshot`, `renderLogCorrelation` |
| `#/api/routes`, `#/api/clients`, `#/api/documentation` | their Snapshot functions |

Conversation shell copy before the handle mounts includes "Opening conversation…", "Connecting to Rocko…", and "Retry conversation". The transcript UI is `mountConversationHandle`.

Install headings include "Add engines and libraries", "Find a package", "Available packages", "Background package setup", "Removal details", "Use local files", "Review details", "Package details and requirements". Many install buttons are `componentManagementButton("Install", ...)` or similar variable labels. When the harvest looks thin next to a function that is thousands of lines, open that function for the verb, then stop.

`#/operations/training` (`trainingRenderer` in `work-operations-workspaces.js` line 458) states: "Training remains opt-in. This page reports real component availability and cost hints; it never downloads, builds, allocates a GPU, or starts a run." Buttons: Refresh catalog, Open model components (navigates to `#/models/engines`). If the catalog has no matching offer, the empty state is "No qualified training component advertised" and dataset, recipe, run, checkpoint, and export controls stay unavailable. Do not describe a training run.

`#/operations/investigate` renders "Activity log": recent metadata from the active log, newest first, with sanitized message details only when requested. Search of retained archives is part of that screen. It is not a global trace replay tool. `#/operations/respond` is an incident picture (host, resources, ERROR/CRITICAL log metadata) with Refresh incident picture and Open investigation. It does not perform recovery itself.

## Tools the agent can call

Two different libraries. Do not merge them.

**Donor harness, not production.** `config/product/harness-library/`:

- `tool-source-manifest.json`: 239 unique donor tools. `production_registry_enabled` false, `execution_enabled` false, `adaptation_required` true.
- `source-manifest.json`: 59 profiles, 18 maintained skills, 33 curated skills. `production_routing_enabled` false, `tool_sequences_enabled` false.
- `required-tool-source-manifest.json`: 21 target tool ids, also `production_registry_enabled` false and `execution_enabled` false. The ids are donor names (`check_task_status`, `fleet_team_apply`, `run_skill`, and the rest of that list). They are provenance for the AR adaptation, not the ids Chat offers.

**Live mediated tools.** `mediated_application_services.py`:

```text
application.<capability_id>
application.<capability_id>.effects
```

`_service_tool_id` adds `.effects` only when the capability is in `MIXED_ACTION_APPLICATION_SERVICE_CAPABILITIES` and the projection is `external_effect`. Effectful calls require exact user approval. Observational calls do not. The five mixed capabilities:

| Capability | Read actions (no `.effects`) | Effect actions (`.effects`) |
| --- | --- | --- |
| `media.hosted` | capabilities, review, list, status | submit, cancel, resume, remove |
| `self_build.manage` | capabilities, status, candidate, candidate_file, candidate_search, candidate_diff, qualification_log, promotion_readiness | assess, propose, prepare, prepare_saved, qualify, review, promotion_handoff |
| `connectors.invoke` | `CONNECTOR_READ_ACTIONS` | `CONNECTOR_EFFECT_ACTIONS` |
| `browser.control` | devices, journal, session.list, status, recipe.list, recipe.get, recipe.preview, snapshot.load, snapshot.list, plan.compile, plan.preview, vision.routes | codegen.export, recipe.derive, download, har.start, har.export, trace.start, trace.export, extract_html, research, interact, journal.clear, navigate, route.set, screenshot, session.close, session.open, snapshot, snapshot.save, layout.inspect, upload, vision.describe, vision.locate, vision.click |
| `models.fleet` | endpoints.status, lmstudio.options, lmstudio.status, capabilities, load_plan, load_presets, presets, route_status, routes, select, status, team_catalog, team_plan, team_status | endpoints.save, endpoints.update, endpoints.remove, lmstudio.inventory, lmstudio.load, lmstudio.unload, lmstudio.reconcile, lmstudio.inspect, lmstudio.recover, load, load_preset_save, load_preset_delete, route_release, team_apply, team_release |

Every other capability is one tool, `application.<capability_id>`, whose actions are still split into observational and effectful by the handler audit in the same file. TTS status reconciliation, Comfy status refresh, transcription, generation and render submission, recovery and cancellation, browser navigation and capture, and web requests stay effect-only. Read that comment before calling a generate action "read-only".

`inventory/mediated-tools.json` lists 17 tools whose ids are written as string literals. They are real and extra: repository search and read, candidate checks, `tool.catalog_page`, `tool.schema`, `web.fetch`, `web.read_page`, `web.search`, plus `application.browser.control.observe` and `application.connectors.invoke.observe`. The factory tools are absent from that file because the id is computed. Do not treat 17 as the size of the tool surface. The surface is one tool per capability, two for each mixed capability, plus these literals.

Chat → Manage and Operations → Govern are where a person meets tools. The manual lists the user-visible name and whether approval is required. It does not paste disposition JSON.

## Tests

The Tester tree has no `tests/` directory. Behavior tests are on the main tree, `E:\AgentRocko\tests`. Index: `inventory/tests-index.json`. How to pick a file: [TESTS.md](TESTS.md).

## Shut down

The control is the top bar, not Settings. `index.html` button `#shutdown-open`, label "Shut down". Dialog title "Shut down Agent Rocko?" Body: "This stops Agent Rocko and asks its runtime supervisor to close every process owned by this distribution." Buttons: Keep running, Shut down. `requestShutdown` in `app.js` posts `/system/shutdown` with `{ confirmation: "shutdown-agent-rocko" }` and a 15 second timeout. Status copy: "Stopping all Agent Rocko processes...", then "Stopped. Closing Agent Rocko..." or "Agent Rocko stopped. This window can now be closed." Timeout: "Shutdown request timed out. Agent Rocko may still be stopping; check its status before retrying."

## What this file is not

It is not the manual. `book/` stays uncreated until a chapter is actually written. It is not a debug runbook: it does not list log paths, ports to probe, or failure recipes beyond the user-visible empty and error copy above.
