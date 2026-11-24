# Manual roadmap

Write `book/` in this order. Later chapters may link backward. Do not start at the video editor or the engine list, because those screens assume the reader already knows the shell, Chat, and Install.

Each chapter is one markdown file. Name it with the number below, for example `book/03-chat.md`. Inside a chapter, follow [PAGE-BRIEF.md](PAGE-BRIEF.md) once per route.

## Definition of done

A chapter is done when:

1. Every route assigned to it has a brief: purpose, how you get there, what is on the screen, every control and what it changes, empty / loading / error / unavailable states, and the next page a person should open.
2. Every control is tied to a function or client method you opened. The navigation blurb in `app.js` is the promise. The renderer is the behavior.
3. Optional engines named on that page point at a row in [CATALOG.md](CATALOG.md), including qualification and whether the component is installed by default.
4. You did not invent a shortcut, a menu, a model name, or a limit that the source does not show.
5. The chapter says which source files you used.

## Passes

Use three passes so the first draft stays reviewable.

| Pass | Do this | Stop before |
| --- | --- | --- |
| 1. Map | Write the shell chapter and a short brief for all 57 routes from [UI-PAGES.md](UI-PAGES.md) plus the matching renderer entry. | Field-by-field settings and timeline tools |
| 2. Controls | Start from `controls/` and [WRITER-FACTS.md](WRITER-FACTS.md). Open the listed function only for behavior, disabled reasons, and labels the harvest missed. | Upstream Comfy, wheel internals, donor trees |
| 3. Libraries | Write the catalog chapters from `inventory/` and the JSON they cite. Attach each library to the page that installs or runs it. | Re-qualifying engines or claiming a job succeeds |

## Chapter order

### 00 — How Agent Rocko is put together

Reader outcome: know what they launched, where files live, and what stays on this machine.

Source: Tester `START HERE.txt` (correct the port from `instance.ini`), `app.json`, `instance.ini`, `config/product/agent-rocko.json`, `native/windows_host/README.md`, `native/windows_guardian/`, `packaging/linux/start.sh` (read only).

Cover: guardian versus runtime, WebView2 UI, one loopback HTTP service, Linux distro import on first use, empty model disk, `Create another copy.cmd`, orderly shutdown, Windows x64 plus WSL 2 plus WebView2. Product default port 10190. This Tester copy is port 10191 and distro `linbox-Agent_Rocko_Tester`. No accounts and no models are in the folder.

### 01 — The window

Reader outcome: move around without guessing which group owns a job.

Source: `src/agent_rocko/ui/index.html`, `app.js` (`NAVIGATION`, `THEMES`, `renderPrimaryNavigation`, `renderSecondaryNavigation`), `app.css`, `secondary-tab-visibility.js`, `rocko-brand.js`.

Cover: groups Start, Create, System. Eleven sections. Hash routes `#/<section>/<tab>`. Sidebar, tab rail, themes (midnight, mono, daylight, contrast, aurora, ocean, plum, ember, sand), density, motion. Welcome can be hidden. Product-state connection and the "Opening workspace…" / retry state when a lazy module fails. Deep links that carry an artifact id, capability id, or component id (`NAV_ARTIFACT_ID`, `NAV_CAPABILITY_ID`).

### 02 — Welcome and Home

Routes: `#/welcome/start`, `#/home/overview`.

Welcome is the first-run guide: product state, optional capabilities, a provider or local model, then Chat. Home's four quick links are Start chatting (`#/chat/conversation`), Connect a model (`#/models/connect`), View work (`#/work/active`), and System status (`#/operations/overview`). Button text and the metric cards are in [WRITER-FACTS.md](WRITER-FACTS.md). First-connection flow also lives under Models → Connect; link it, and write the controls in chapter 08.

### 03 — Chat

Routes under `#/chat/`: conversation, canvas, process, team, context, artifacts, evidence, manage.

This is the largest day-to-day chapter. One selected orchestrator owns the transcript, Canvas, team, and evidence. Master Rocko and sub-orchestrators keep separate transcripts. Say that switching tabs does not create a new agent.

Read, in order: `renderConversationFoundation` in `app.js`, `conversation-client.js`, `chat-markdown.js`, `chat-artifact-actions.js`, `chat-canvas.js`, `setup-chat-bridge.js`, `canvas-workspace.js`, `canvas-client.js`, `canvas-browser-tools.js`, `workspace-registry.js`, `orchestrator-workspaces.js`, `orchestrator-client.js`, `governance-client.js`, `governance-workspaces.js`, `agent-profile-panel.js`, `capsule-memory-panel.js`, `execution-history-panel.js`, `execution-grant-panel.js`, `skill-candidate-panel.js`, `workspace-checkpoints.js`, `workspace-task-permissions.js`.

Backend to cite, not to narrate line by line: `orchestrator_fabric.py`, `conversation_authority.py`, `conversation_branches.py`, `model_harness_runtime.py`, `mediated_tool_registry.py`, `canvas_application_services.py`.

Subsections:

- Chat: send, stream, pause, approvals, orchestrator switcher, markdown, artifact chips that open Media.
- Canvas: nodes, revisions, selections, files handed off from a workspace, browser-research tools, link to install `tools.browser-control`.
- Process: operations, routes, limits, blockers for this capsule.
- Team: workers, delegated leaders, mailboxes, assignments, review.
- Context: pressure, history, memory scope, provenance.
- Artifacts: this orchestrator's outputs and links into Media, Create, and Projects.
- Evidence: receipts, checkpoints, review, verification, traces.
- Manage: resources, tools, permissions, recovery. Disabled when the write is not available.

### 04 — Work

Routes under `#/work/`: active, orchestrators, workers, schedules, inbox, history.

Active, orchestrators, and inbox render in `app.js` (`renderWorkActive`, `renderWorkOrchestrators`, `renderWorkInbox`). Workers, schedules, and history come from `work-operations-workspaces.js`. Also read `operations-client.js`, `work-view-model.js`, `workflow-directory-panel.js`, `orchestration-run-panel.js`, `orchestration-workflow-panel.js`.

Explain the difference between this section and Chat → Process / Team: Work is the portfolio view. Chat tabs stay on the selected orchestrator.

### 05 — Create

Routes under `#/create/`: studio, speech, visual, audio, text, finish, workflows.

Studio is `renderCreateStudio` in `app.js`. Speech, Image & Video, Music & Audio, Specialist Text, and Workflows are lazy renderers in `creative-workspaces.js`. Audio Edit & Finish is `finish-workspace.js`. Music & Audio is one route with local tabs AI Engines, Soundtrack Composer, Beat Analysis, and Project Transcription. Soundtrack Composer is the audiogen path. The Omni primary-button verb changes with mode. Both are written out in [WRITER-FACTS.md](WRITER-FACTS.md). Controls are already harvested in `controls/04-create.md`.

Also open the panels those workspaces mount:

- Speech: `tts-client.js`, `tts-voice-batch.js`, `tts-whisper-panel.js`, `tts-worker-panel.js`
- Image, video, music, text: `omni-client.js`, `creator-production-panel.js`, `hosted-media-panel.js`
- Workflows: `comfy-client.js`, `comfy-extensions-panel.js`, `comfy-extension-search.js`, `comfy-extension-preparations.js`, `comfy-extension-publications.js`, `comfy-model-search.js`, `comfy-placement.js`, `comfy-preview-panel.js`, `comfy-requirements-panel.js`, `workflow-recovery-controls.js`
- Finish: `media-process-client.js`, `media-operation-inputs.js`

Chapter 12 lists each engine. This chapter says which control picks an engine and what the screen shows before that engine is installed.

Specialist Text is AnyGPT's text-chat contract. The navigation copy says audio, image, and video inputs stay unavailable there.

### 06 — Media

Routes under `#/media/`: library, player, lineage. All three render in `app.js` (`renderMediaLibrary`, `renderMediaPlayer`, `renderMediaLineage`).

Also read `media-library-controls.js`, `media-library-view-model.js`, `media-library-filters.py` is the server filter; the UI state fields are on `uiState.media` in `app.js` (layout, family, query, source, tag, collection, pin, sort). Player covers image, audio, video, waveform, and captions. Lineage is exact manifest parents and producer facts. The navigation copy says the view does not invent relationships.

`artifact-client.js` is the shared identity used by Chat, Create, Media, and Projects. Explain `sha256:` artifact ids once here and link from the other chapters.

### 07 — Projects and the video editor

Routes under `#/projects/`: all, video, deliverables, from `project-workspaces.js` and `vme-client.js`.

All Projects and Deliverables can be one section each. Video Editor needs its own headed subsections. `controls/06-projects.md` already splits the route into the editor, the inspectors, and the tool panels. Command modules (`vme-layers.js`, `vme-timeline-edits.js`, `vme-edit-modes.js`, `vme-media-placement.js`) are gestures inside the editor, not extra screens. `vme-live-player.js` has no literal button labels. The map is in [WRITER-FACTS.md](WRITER-FACTS.md).

| Tool | File |
| --- | --- |
| Project list, editor shell, deliverables | `project-workspaces.js` |
| Layers and mix | `vme-layers.js` |
| Timeline edits | `vme-timeline-edits.js` |
| Edit modes | `vme-edit-modes.js` |
| Effects clipboard | `vme-effect-clipboard.js` |
| Live preview and player | `vme-live-preview.js`, `vme-live-player.js` |
| Curves and motion | `vme-curve-editor.js`, `vme-motion-presets.js` |
| Text style | `vme-text-style.js` |
| Beats | `vme-beat-tools.js` |
| Speech on the timeline | `vme-speech-panel.js` |
| Placing media | `vme-media-placement.js` |
| Import | `vme-project-import.js` |
| JSON studio | `vme-json-studio.js`, `vme-json-snippets.js` |
| Creator audio / beats / transcription workspaces | `vme-creator-workspaces.js` |

Server behavior worth citing while you write controls: `vme_application_services.py`, `vme_project_store.py`, `vme_ffmpeg_compiler.py`, `vme_render_runtime.py`, and `src/vme_core/` (beat analysis, render contract v2). FluidSynth and the soundfont are optional components, not part of simply opening the editor.

### 08 — Models

Routes under `#/models/`: connect, library, install, load, lmstudio, loaded, routes, connections, capacity, engines, playground.

Install and Routes render in `app.js` (`renderModelsInstall`, `renderModelsRoutes`). The other nine come from `model-workspaces.js`. LM Studio also has `lm-studio-workspace.js`. Connections and first-run keys use `endpoint-settings.js`, `endpoint-key-intake.js`, `first-connection.js`, `connector-accounts.js`. Install review uses `components-client.js` and `pack-acquisition.js`.

Write Connect as the path Welcome points at. Write Playground as a direct inference test with no durable agent and no memory. Write Install as the only place large downloads and builds start, after the review screen.

Preset cards render on `#/models/library`. The four inference-team specs are a panel on `#/models/capacity` (`renderTeamControls`). Review plans a team. Apply creates the logical team and its capsules and does not download, install, start, or take a model route. Roles and seat bounds are in `inventory/inference-teams.json` and [WRITER-FACTS.md](WRITER-FACTS.md). Preset names and engine families belong in chapter 12. This chapter documents the screens.

### 09 — Operations

Routes under `#/operations/`: overview, observe, evaluate, training, respond, govern, investigate.

Overview, Observe, and Investigate render in `app.js`. Evaluate, Training, Respond, and Govern come from `work-operations-workspaces.js`. Governance panels are in `governance-workspaces.js`.

Training's renderer says the page reports component availability and cost hints and never downloads, builds, allocates a GPU, or starts a run. Its buttons are Refresh catalog and Open model components. Investigate's renderer is the Activity log: recent sanitized metadata, with message detail only on request. Respond shows an incident picture and does not itself recover an operation. Copy and empty states are in [WRITER-FACTS.md](WRITER-FACTS.md). Do not describe a training run.

### 10 — API

Routes under `#/api/`: server, routes, clients, documentation. All four render in `app.js`.

One public ingress. Capabilities and OpenAPI come from the application-service catalog (71 capabilities, 73 route entries in both the development and Tester catalogs). Clients shows authorization, scopes, and limits. The navigation copy says credential values stay hidden and unsupported credential edits stay explicit. Documentation is the in-app reference for Codex, other tools, and remote programs that use the same ingress.

Cite `application-services.json`, `contracts/product/agent-rocko-openapi-v1.json`, and `api-examples-v1.json`. The manual's API chapter can summarize groups and point at the live Documentation tab for the full schema. Do not paste the entire OpenAPI document into the book.

### 11 — Settings

Routes under `#/settings/`: general, appearance, intelligence, creation, system, advanced.

General and Appearance render in `app.js`. The other four come from `settings-workspaces.js` and `settings-client.js`. System also mounts `runtime-update-panel.js`, `runtime-update-client.js`, `host-storage-panel.js`, `server-access-panel.js`, and `self-build-readiness.js`.

Settings is searchable configuration. Per-job parameters stay on the Create and editor pages. Intelligence links back to Chat and Models. Creation links back to the studios. System links to Install, Engines, API, and Operations. Advanced is contracts, runtime limits, compatibility, and diagnostics.

The durable catalog is four keys, in `inventory/settings-keys.json`: `general.show_welcome`, `appearance.theme`, `appearance.density`, `appearance.motion`. General's visible control is Hide Welcome / Show Welcome, plus Open Welcome while the guide is shown. Appearance adds the nine theme cards, Comfortable / Compact, Restrained / Reduced, and Reset appearance. Intelligence, Creation, System, and Advanced are directories and status panels. Accounts is on Intelligence. Runtime updates are on System. Host storage and the speech cache render on Media Library, not on a Settings tab. Server access renders on API Server and API Clients. The exact labels and the "navigation promise is wider than the renderer" cases are in [WRITER-FACTS.md](WRITER-FACTS.md). Write a settings row only for a control that file or `controls/09-api-settings.md` shows.

### 12 — Libraries, engines, and runtimes

Reader outcome: know what can be installed, what is already in the base, and what the catalog itself marks as pending or deferred.

This chapter is the index. Every row comes from [CATALOG.md](CATALOG.md) and the JSON under `inventory/`. For each family, name the page that installs it and the page that runs it.

Families, in this order:

1. Base runtime: Windows host, WebView2, Linux rootfs, CPython 3.14.7, shared media tools.
2. Inference engines and fleet presets (19 inference components, 19 fleet presets).
3. Frontier CLIs: Codex and Grok.
4. Speech engines and the 20 lock entries.
5. Omni engines (12) and their model packs.
6. ComfyUI, custom nodes, and workflow graphs.
7. Video, MIDI, and FluidSynth.
8. Browser control.
9. Built-in audiogen recipes. The user path is Soundtrack Composer on `#/create/audio`, through `vme.audio`. Numpy recipes do not wait on FluidSynth. Fluidsynth recipes raise `vme.audio.backend_not_qualified` until the qualified binary and soundfont exist. Static rows are in `inventory/audiogen-recipes.json`. Thirteen extra numpy Thumpr styles are registered beside them. See [WRITER-FACTS.md](WRITER-FACTS.md).
10. Harness behavior library under `config/product/harness-library/`. Donor evidence only: 239 tools are not production-registered. Live tool ids are `application.<capability_id>` and `application.<capability_id>.effects` for the five mixed capabilities. The rule is in [WRITER-FACTS.md](WRITER-FACTS.md).
11. Application-service capabilities (71) grouped by prefix.

Call out the catalog limits you already extracted:

- `tts.vits` is `pending_ar_qualification`. The other 61 optional components are `qualified` in the catalog.
- `system.native-build` in the shared dependency groups is `pending_ar_qualification`.
- Omni engine confidence: MiniMax Music 3 is `verified`. The other eleven engines are `deferred` / `source_transferred`.
- `published-skill-routes.json` has an empty `assignments` list. Do not write a skill-store chapter as if routes were published.
- Several inference summaries say private RTX 3090 proof and "other hardware is unqualified" or "no weights included." Keep those limits next to the engine name.
- `default_installed` is true only for `omni.core` and `tts.core`.

### 13 — How a job moves

A short chapter for people who want the truth behind the pages, after the pages exist. One diagram in words:

Windows guardian → runtime host → Linux service on the copy's port → UI session and `/api/v1` → application-service registry → the authority that owns the job (orchestrator, model route, speech, Omni, Comfy, or the video project) → resource broker → private worker when the work is heavy → artifact in the media library.

Files: `src/agent_rocko/cli.py`, `application_services.py`, `application_service_http.py`, `served_ui.py`, `global_resource_broker.py`, `private-workers.json`. The October app map's mermaid diagram is still a fair sketch. Re-check names against these files before you copy it.

State the boundaries a reader can hit: a chat reply, an accepted review, a saved artifact, and a finished video export are different completions. Cancellation and approval stay on the page that offered them.

## Suggested book files

```
book/
  00-arrangement.md
  01-window.md
  02-welcome-home.md
  03-chat.md
  04-work.md
  05-create.md
  06-media.md
  07-projects-video.md
  08-models.md
  09-operations.md
  10-api.md
  11-settings.md
  12-libraries.md
  13-how-a-job-moves.md
  14-everyday-paths.md
  15-development-changes.md
  16-glossary.md
  README.md
```

Chapters 14 to 16 were added after the page chapters: 14 puts several pages in the order a person might use them, 15 lists how the packaged Tester copy differs from the development build (the page chapters describe the development tree), and 16 is the glossary. `book/README.md` is the table of contents and the "last checked" table.

## Status, 2026-10-30

All of chapters 00 to 16 exist and every one of the 57 routes has a brief. Each page chapter had a line-by-line pass against the Tester source, then on 2026-10-30 was re-baselined to the development tree (chapters 01-14 and 16 rewritten, chapter 15 shortened); both passes are logged in [MANUAL-VALIDATION.md](MANUAL-VALIDATION.md). The app is under construction, so labels can drift again. Nothing has been run: no live tests and no screenshots, so the figure lists in the chapters are plans. Run `python -I tools/audit_manual.py` after any change to confirm the route count, the links and the tree comparison.
