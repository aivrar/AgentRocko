# A13-V Video, media library, canvas and creator

Scope: the video maker and editor (`vme_*`), finished media and hosted media, the media inspection and library helpers (`media_*`), the canvas (`canvas_*`), creator production and its checkpoint delivery, model images, the `creator_data/` folder and the `src/vme_core` package. 65 files in all (46 Python modules in `src/agent_rocko`, 11 data files in `creator_data`, 8 files in `src/vme_core`). The music engines (`omni_*`, `yue2_*`, `audio_composition.py`, `src/audiogen/`) belong to the other worker and are only named here where this area calls them.

Word list used below. "CAS" is the content-addressed artifact store: every saved file is named by its SHA-256 (`sha256:<64 hex>`) and is immutable. "Capability" is one named service on AR's single application ingress (for example `vme.render`); each is registered as an `ApplicationServiceBinding`. "H2" is the code's name for the global resource broker that admits and meters every native process. "Donor" is the code's word for the older stand-alone Video Maker Editor project that this code was ported from (not verified, I did not open that project).

## In one paragraph

This area lets a person or a model make a video inside AR. A video is a saved project (a JSON timeline of clips, tracks, transitions, effects, captions and audio) that references pictures, clips, speech and music only by artifact identity, never by file path. Projects can be edited by typed commands, narrated automatically by a "creator production" recipe (shots, narration through the speech engine, captions, review gate, then render), and rendered by a compiler that turns the project into one FFmpeg command which runs as a contained, resource-governed child process. The finished MP4 goes into the shared artifact store, which is also the media library the pages browse. Beside the video maker the area holds a general "finish media" service (trim, normalise loudness, extract a frame or audio, remux), a strict audio editor, a hosted-media service that calls OpenAI and xAI image and video APIs with the user's own API keys, and the canvas: a small durable per-agent whiteboard of references that can also show a contained live preview of a web app.

## How it works

The common shape: every service is built once in `src/agent_rocko/cli.py` (runtimes constructed at `cli.py:1790-1881`, `:2024`, `:2344`; bindings published at `cli.py:2684-2865`) and exposed through the application ingress as capabilities. Callers send a small JSON payload with an `action`; the handler validates every field, refuses paths, URLs and FFmpeg text, and works only with artifact identities, opaque operation ids and idempotency keys.

Path 1, editing a project by hand (what the video pages do):
1. `vme.projects` (`vme_application_services.py:2787`, handler `project_handle` at `:2851`) creates, loads, replaces, deletes, quarantines and imports named projects. The files are written by `AgentRockoVmeProjectStore` (`vme_project_store.py:1081`), atomically, with three backup copies (`:1004`) and size and count limits (`:35-50`).
2. Media reaches a project in two steps. Bytes are first staged and published to the CAS: either `vme.media_upload` (resumable chunks, `vme_media_upload.py:42`, bound at `vme_application_services.py:2793`) or small base64 `ingest_media` (`:3307`). Then a `register_artifact` command puts the artifact in the project's `media_bin`.
3. `vme.timeline` (`timeline_handle` at `vme_application_services.py:3075`) applies typed commands (`_COMMAND_TYPES`, `:145`: add and move clips, tracks, transitions, `set_subtitle_clips`, `compound`, and so on). Each command goes through `VmeApplicationAuthority.execute` (`:1039`). It checks an optimistic revision, records the command in `vme_commands` for idempotent replay, runs the transform, writes the project with an `agent_rocko_authority` marker (so an interrupted save can be recovered), and appends an ordered event to `vme_events`. `preview` runs the same transform without saving.
4. Other pieces add content to the timeline: SRT or cue import (`import_subtitles` at `:3179`, parsing in `vme_subtitles.py`), speech-to-subtitle (`vme_transcription.py:509`), beat markers (`vme_beat_markers.py`), donor JSON import (`vme_project_import.py`).

Path 2, rendering a project to a file:
1. `vme.render` `submit` (`vme_application_services.py:3769`) calls `VmeProjectRenderRuntime.render` (`vme_render_runtime.py:1624`). It first calls `analyze` (`:1161`), which loads the saved project at the exact revision, verifies every referenced media artifact in the CAS, loads and verifies analyzed beat sources (`vme_beat_artifacts.py`) and Speech sidecars (`vme_tts_sidecars.py`), picks an encoder (`vme_video_encoders.py:72`), and checks temporary disk space.
2. If ready, it reserves a durable operation document (`VmeRenderOperationAuthority.reserve`, `:345`) and queues it. There is one worker thread and room for three more queued jobs (`:93-95`). A full queue refuses with `VmeRenderCapacity`.
3. The worker runs `_execute` (`:1726`). It resolves each source to a verified private path, probes each with `ffprobe` through the resource-governed runner (`_probe`, `:1368`), then calls `compile_vme_ffmpeg_plan` (`vme_ffmpeg_compiler.py:2861`). The compiler is pure: it checks the project, applies track mix (`vme_track_mix.py`), plans transitions (`vme_core.bridge_render_contract.plan_transitions`), compiles beat reactors (`vme_core.manual_beat_reactors`), builds background, per-clip video and audio chains, overlays by track order, text, then mixes all audio into one limited stereo stream. It returns a `VmeFfmpegPlan` (arguments, filter graph, text sidecar files, dependencies, RAM estimate, plan hash) without running anything.
4. The runtime writes the text files and the filter graph to a private work folder (`-filter_complex_script`, `:1928-1936`) and runs FFmpeg through `ResourceGovernedNativeProcessRunner` (`:1955`). If a GPU encode is rejected or fails and the project allows it, it retries once on the CPU (`:1969-2002`). Output goes to `<artifact temporary root>/vme-render-<sha>.mp4`.
5. `_persist` (`:1462`) probes the output (it must have video and audio), stores it in the CAS as `video/mp4` with provenance, stores a JSON processing receipt as a second artifact, pins both with references, and marks the operation `completed`. The result includes `output_artifact`, `processing_receipt_artifact_id` and `output_facts` (`media_probe_facts.py`). Failed, cancelled and uncertain outcomes are distinct states; a restart marks half-finished jobs `indeterminate` or `cancelled` (`_reconcile_abandoned_operations`, `:759`), and `recover` (`:2303`) queues a separate recovery step for an uncertain job (`_recover_execute`, `:2363`; I did not read that step).
6. Callers poll `operation` (optionally waiting up to 20 s), read `events`, or `cancel`.

Path 3, a model asks for a narrated video (`vme.production`, `creator_production.py`):
1. The model tools are `application.vme.production` (start, resume, approve, cancel) and `...production.observe` (preview, status, list); the model-facing instructions are in `task_execution_authorization.py:462-472`.
2. `preview` (`creator_production.py:272`) validates the plan and calls `build_vme_production_project` (`vme_production.py:325`), which turns shots (image or video artifact ids, durations, captions, narration, motion, look, transition), audio tracks (any audio artifact such as music) and output settings into an editable `vme.project`. It adds temporary "production_script" text clips holding each shot's narration (`:290-301`).
3. `start` (`:372`) saves a durable production row, pins the input artifacts, and launches one background thread (`_work`, `:562`). Only one production runs at a time (`_admission`, `:427`).
4. `_work` creates the named project, then runs a Speech batch (`VmeSpeechBatchRuntime`, `vme_speech_runtime.py:97`). The batch plan (`speech_batch_plan`, `vme_speech_plan.py:38`) picks the text clips. For each one the batch submits a TTS job, waits, imports the audio (`_generate`, `vme_speech_runtime.py:280`) and, when captions are on, makes an SRT and a timing JSON ("sidecars"). `placement_command` (`vme_speech_plan.py:116`) builds one compound command that registers the audio, adds the audio clip with its `sidecars`, and adds caption text clips; it is applied through the normal `vme.timeline` handler (`vme_speech_runtime.py:361`). The script clips are then removed (`creator_production.py:637`).
5. The production stops at `awaiting_review` with warnings (subtitle reading speed, caption provenance, narration timing; `:658-665`). `approve` (`:894`) needs the current `expected_review_token`. Only then does `_work` start the render and wait for it (`:667-702`) through the same `vme.render` runtime as Path 2.
6. Music and other sound: the recipe takes finished audio artifacts as `audio_tracks` (`vme_production.py:688`). They come from elsewhere: the `vme.audio` composer (`vme_audio_generation.py:876`, uses `src/audiogen` and optionally FluidSynth) or the Omni music engines. Beat maps for beat-reactive effects come from `vme.beats` (`vme_beat_analysis.py:1262`), which decodes the audio with one fixed FFmpeg command, runs the onset analysis in-process (`vme_core.audio_beat_analysis`) and stores a beat map and receipt in the CAS.

Path 4, delivery back to the conversation: when a render started from a chat finishes, `RenderCompletionDelivery` (`render_completion_delivery.py:71`) appends a `chat.media.result` event to the conversation that asked for it (no model call), and `ProductionStageDelivery` (`production_stage_delivery.py:85`) wakes the model at production checkpoints. Both are bound to the workflow delivery loop at `cli.py:2690-2693` and `:2749-2753`.

## Where to start reading

1. `src/agent_rocko/cli.py:1790-1881` and `:2684-2865`: the composition root for this whole area. Shows which runtime gets which store, which process runner, and which capability ids are published.
2. `src/agent_rocko/vme_application_services.py:506` (`VmeApplicationAuthority`) and `:2787` (`build_vme_application_service_bindings`): projects, uploads, timeline commands, events. Largest file of the area; `execute` at `:1039` is the heart.
3. `src/agent_rocko/vme_render_runtime.py:1624` (`render`) and `:1726` (`_execute`): the durable render job from admission to CAS.
4. `src/agent_rocko/vme_ffmpeg_compiler.py:2861` (`compile_vme_ffmpeg_plan`): the project-to-FFmpeg compiler. `vme_core/bridge_render_contract.py` and `vme_core/contracts/render_contract.v2.json` define the rules it follows.
5. `src/agent_rocko/creator_production.py:182` (`CreatorProductionRuntime`) and `:562` (`_work`): the narrated-video recipe and its review gate.
6. `src/agent_rocko/vme_project_store.py:1081` (`AgentRockoVmeProjectStore`): where projects live on disk and what a valid project is (`_validated_project`, `:938`).
7. `src/agent_rocko/hosted_media_runtime.py:37` and `hosted_media_worker.py:48` (`execute`): hosted OpenAI and xAI jobs.
8. `src/agent_rocko/canvas_authority.py:139` (`CanvasAuthority`) with `canvas_application_services.py:111`: the canvas store and its service.

## Every file

### Video maker: project, timeline, production

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/vme_project_store.py` | 2008 | Saves and loads VME projects as JSON files under `<state>/projects/vme` (current project, named projects, 3 backups, a keyed inventory), validates the project shape, limits and beat attachments, quarantines unreadable projects. |
| `src/agent_rocko/vme_application_services.py` | 3953 | The video service layer: `VmeApplicationAuthority` (revision-checked commands, idempotent replay, ordered events, artifact reference pinning) and the capability bindings `vme.projects`, `vme.timeline`, `vme.media_upload` and `vme.render`. |
| `src/agent_rocko/vme_production.py` | 876 | Compiles a bounded production plan (shots, audio tracks, captions, transitions, output) into one editable path-free project document; provider calls: none. |
| `src/agent_rocko/vme_media_upload.py` | 336 | Resumable, chunked browser upload staging (SQLite plus files, 24 hour expiry, 2 active uploads, 8 GiB per file) that ends in an immutable artifact; registration into a project stays a separate command. |
| `src/agent_rocko/vme_project_import.py` | 271 | Reviews and imports donor project JSON; source file names only mark missing media and are never opened; the original JSON is archived as an artifact. |
| `src/agent_rocko/vme_subtitles.py` | 369 | SRT parsing, cue normalisation, subtitle style and offset checks, builds typed text clips (subtitles are ordinary text clips). |
| `src/agent_rocko/vme_track_mix.py` | 159 | Validates per-layer settings (volume, mute, solo, opacity, blend, effects, normalise) and folds them into clips at render time; remaps track references when tracks are renumbered. |
| `src/agent_rocko/vme_transcription.py` | 891 | `vme.transcription`: runs the shared `tts.transcribe` service on an audio artifact and places the timed words as subtitle clips through `vme.timeline`; owns no model or process. |
| `src/agent_rocko/vme_tts_sidecars.py` | 66 | Reads and checks the Speech sidecars (SRT and timing JSON, by artifact id) attached to a project's audio clips against the audio's provenance. |
| `src/agent_rocko/vme_speech_plan.py` | 169 | Pure functions: choose which text clips to speak (selected, track or all, 1 to 100), and build the single compound command that places finished speech and captions in the timeline. |
| `src/agent_rocko/vme_speech_runtime.py` | 455 | Durable timeline Speech batches (`vme.speech`): one background thread submits TTS jobs one by one, retains audio and sidecars, places them, supports resume, retry of confirmed failures, cancel and forget. |
| `src/agent_rocko/creator_production.py` | 999 | `vme.production`: the durable narrated-video recipe (project, Speech, captions, review gate, render), including the review warnings, owner and grant checks, and the capability binding. |
| `src/agent_rocko/production_stage_delivery.py` | 791 | Returns production checkpoints (awaiting review, paused, completed, and so on) to the model on the existing background delivery loop, with deadline, revocation and Full-auto grant checks. |
| `src/agent_rocko/production_stage_notice.py` | 55 | The typed `production.stage` checkpoint event and its validator; says explicitly it grants no authority. |

### Video maker: render, compile, encode

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/vme_ffmpeg_compiler.py` | 3585 | Pure project-to-FFmpeg compiler: filter graph, transitions, effects, keyframes, key-colour, text, beat reactors, audio mix, RAM estimate, plan hash. Runs nothing. |
| `src/agent_rocko/vme_render_runtime.py` | 2752 | `VmeProjectRenderRuntime`: analysis, durable operation store, one worker plus queue, probing, FFmpeg run, GPU-to-CPU fallback, output persistence to the CAS, cancel, recover, shutdown. |
| `src/agent_rocko/vme_video_encoders.py` | 95 | Encoder choice: `libx264` on the CPU or `h264_nvenc` on one named GPU; encoder arguments, CUDA environment and a VRAM estimate. |
| `src/agent_rocko/vme_background.py` | 128 | Builds the bounded background source (colour, pattern, grain, animation); the only code that writes background filter syntax. |
| `src/agent_rocko/render_completion_delivery.py` | 244 | Puts a render's result notice into the chat that requested it, once, without calling a model; also validates media notices (including Comfy ones). |

### Video maker: beats, audio, music helpers

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/vme_beat_analysis.py` | 2245 | `vme.beats`: durable beat analysis of an audio artifact (fixed FFmpeg decode under H2, in-process onset detection, beat map and receipt into the CAS), plus manual BPM previews. |
| `src/agent_rocko/vme_beat_artifacts.py` | 573 | Verifies stored beat maps and their receipts in the CAS and hands them to the pure qualifier in `vme_core`; used by render and markers. |
| `src/agent_rocko/vme_beat_markers.py` | 53 | Returns verified analyzed beat markers for timeline editing. |
| `src/agent_rocko/vme_audio_generation.py` | 1289 | `vme.audio`: generates a WAV from the algorithmic composer (`audiogen`, optional FluidSynth) as a durable operation; imports the result to the CAS. |
| `src/agent_rocko/vme_fluidsynth.py` | 186 | Renders MIDI with a qualified FluidSynth command-line component through the contained runner. |
| `src/agent_rocko/vme_recipe_selection.py` | 58 | Picks a music recipe by mood, energy and brightness dials with a seeded weighted draw; imports `audiogen` lazily. |

### Finished media, audio editing, hosted media, inspection

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/finished_media_contracts.py` | 794 | The strict `FinishedMediaPlan` (nine modes: audio finish and compose, measure loudness, extract frame, video finish, extract audio, replace and add audio, remux) and the compiler from that plan to FFmpeg arguments; accepts no shell text, filters or paths. |
| `src/agent_rocko/finished_media_runtime.py` | 2064 | `media.finish` runtime: durable CPU-first jobs (analyze, submit, recover, cancel, events), probe, run, validate, persist to the CAS with a receipt. |
| `src/agent_rocko/finished_media_application_services.py` | 292 | The `media.finish` capability binding; its old `vme.render` alias is switched off in the product (`cli.py:2687`). |
| `src/agent_rocko/finished_media_loudness.py` | 137 | Two-pass loudness calibration: reads measured statistics and rewrites the one compiled `loudnorm` node; checks the encoded result. |
| `src/agent_rocko/media_audio_application_services.py` | 1045 | `media.audio`: strict audio editing (cut, trim, fades, gain, tempo, pitch, EQ, reverb, compressor, gate, normalise; up to 128 edits) done in-process by `tts_audio_core`, with peaks for waveforms; imports results to the CAS. |
| `src/agent_rocko/media_inspection.py` | 63 | Builds the FFmpeg arguments for a still-frame extraction and an EBU R128 loudness measurement, and parses the loudness summary. |
| `src/agent_rocko/media_probe_facts.py` | 35 | Turns an ffprobe result into the plain facts a model reads (duration, streams, size, audio format); says silence was not measured. |
| `src/agent_rocko/media_type_compatibility.py` | 19 | Treats a few audio media-type aliases (ogg and opus, wav, flac) as equal for already verified identical bytes. |
| `src/agent_rocko/media_library_filters.py` | 87 | The media library's metadata-only filters (source, subfolder, name prefix, prompt id, since, sort) as SQL, the display-name rule and a stable paging order. |
| `src/agent_rocko/hosted_media_contracts.py` | 146 | The hosted-media capability table (OpenAI and xAI image and video models, modes, settings, limits) and the request normaliser; requires a billing confirmation and a saved provider key. |
| `src/agent_rocko/hosted_media_runtime.py` | 432 | `HostedMediaRuntime`: durable jobs (max 2 active, 64 kept), input staging, one worker child process per attempt, resume, import of outputs into the CAS, cancel, remove. |
| `src/agent_rocko/hosted_media_worker.py` | 228 | The child process: reads one job folder, reads the API key from the credential vault, uploads inputs, submits, polls, downloads, writes a result receipt. |
| `src/agent_rocko/hosted_media_transport.py` | 211 | Bounded HTTPS to the two provider hosts: JSON, streamed multipart upload, asset download; no redirects with a key, no replay of a POST. |
| `src/agent_rocko/hosted_media_application_services.py` | 83 | The `media.hosted` capability binding and the shutdown participant that stops the runtime. |
| `src/agent_rocko/image_artifact_validation.py` | 38 | Checks that an image artifact's first bytes match its declared type (PNG, JPEG, GIF, WebP, BMP, up to 20 MiB); not a decode. |
| `src/agent_rocko/model_images.py` | 61 | Reads an image artifact and makes a size-limited JPEG data URL for a vision model at the provider boundary; limits scale with the route's context size. |

### Canvas

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/canvas_authority.py` | 2189 | `CanvasAuthority`: one SQLite database of canvases (nodes, edges, groups, events, command receipts) with revisions, change tokens, lifecycle, authorization hook and a recoverable outbox for artifact retention. |
| `src/agent_rocko/canvas_contracts.py` | 752 | Strict bounded value types for canvases (viewport, node, edge, group, snapshot, summary, directory page, event page, mutation receipt) and their limits. |
| `src/agent_rocko/canvas_application_services.py` | 427 | The `canvases.read` and `canvases.manage` bindings: snapshot, directory, events, create, apply, transition, attach a file or artifact, manifest compile, preview actions. |
| `src/agent_rocko/canvas_preview.py` | 452 | Publishes an immutable web-app bundle as an artifact and serves it from a short-lived loopback server to a managed browser session so an agent and the person see the same page. |

### Learning recorder (misfiled here by name)

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/production_learning.py` | 220 | Records content-free model-turn learning trajectories for the harness (hashes and counts, no prompts or output). Nothing to do with video; "production" here means "not a test". |

### Packaged data

| File or folder | Count | What it does |
|---|---|---|
| `src/agent_rocko/creator_data/omni-engines-additions.json` | 1 (56 lines) | Adds the `yue2` music engine and its three variants to the Omni engine catalog; read by `omni_engine_catalog.py:363`. |
| `src/agent_rocko/creator_data/component-packs/` | 5 (61 to 111 lines each) | Download locks for the YuE2 model packs (`omni.yue2`, `-q4`, `-bf16`, `-instrumental`, `-real-audio`): file names, hashes, sizes, source URLs, licences. Globbed by `component_packs.py:607`. |
| `src/agent_rocko/creator_data/component-pack-assets/` | 5 (20 to 21 lines each) | CycloneDX software bills of materials for those packs; each pack lock points at its file through an `ar-bundled://product/src/agent_rocko/creator_data/component-pack-assets/...` address. |

### `src/vme_core` (pure video logic, imported as the top-level package `vme_core`)

| File | Lines | What it does |
|---|---|---|
| `src/vme_core/__init__.py` | 114 | Re-exports the package and sets `DONOR_COMMIT`. |
| `src/vme_core/bridge_render_contract.py` | 872 | Loads the versioned render contract JSON; validates output modes, plans transitions, builds render preflight and manifest. |
| `src/vme_core/contracts/render_contract.v2.json` | 85 | The single source for transition types, timeline semantics and the `vme.render-contract/2` rules; also served to the browser. |
| `src/vme_core/bridge_anim.py` | 616 | Names, defaults, clamps and easing for animatable properties (keyframes and beat targets) and turns keyframes into FFmpeg expressions. |
| `src/vme_core/manual_beat_reactors.py` | 1739 | Compiles manual and analyzed beat reactors into per-clip numeric expressions; refuses what it cannot represent exactly. |
| `src/vme_core/audio_beat_attachments.py` | 1047 | Pure qualification of artifact-backed analyzed-beat sources and their processing evidence into frozen path-free values. |
| `src/vme_core/audio_beat_analysis.py` | 351 | Onset-energy beat analysis over decoded mono float PCM; bounded, deterministic. |
| `src/vme_core/manual_beat_map.py` | 132 | Builds a bounded beat map from a typed BPM and offset. |

## Connections

- Called by:
  - `cli.py` builds every runtime and registers every binding (see "How it works").
  - `legacy_api.py:215-314` and `:3320-3401` re-export all binding builders for older callers.
    *removed 2026-11-23 (commit 4b373b2): `legacy_api.py`*
  - `product_application_services.py:750` (media page listing), `:708` (image check) use `media_library_filters` and `image_artifact_validation`; `product_artifacts.py:20` and `:3036` use `media_library_filters` for its SQL.
  - `model_provider.py:1302` and `browser_vision.py:18` use `model_images`; `browser_vision.py:122` calls `FinishedMediaRuntime.owned_completed_image`.
  - Model-facing tools: `mediated_application_services.py:668-797` (read projections for `vme.*`, `media.*`, `canvases.read`), `task_execution_authorization.py:168` and `:462` (allowed production actions and the model's instructions), `mediated_canvas_tools.py` and `task_canvas_permissions.py` (canvas tools; `task_canvas_permissions.py:3` imports `canvas_preview.preview_manifest`).
  - The workflow delivery loop: `workflow_completion_delivery.py:180-198` creates `RenderCompletionDelivery` and `ProductionStageDelivery`; `orchestrator_fabric.py:149`, `:4082`, `:4101` validate production and media notices; `comfy_completion_delivery.py:14`, `runtime_update_delivery.py:10`, `component_setup_jobs.py:231`, `runtime_update_jobs.py:268`, `comfy_workflow_runtime.py:2405` import `validate_render_origin` from here.
  - `media_type_compatibility` is also used by `tts_application_services.py`, `omni_application_services.py`, `omni_generic_generation.py`, `comfy_workflow_runtime.py`, `comfy_completion_delivery.py`.
  - `served_ui.py:90` imports project limits and serves the `vme-*.js` UI files (`served_ui.py:191` and `:389-438`); `product_state_domain_providers.py:30` reads the project inventory; `component_application_services.py:88` reuses `VmeMediaUploadError`; `api_contracts.py:27` imports canvas contracts; `harness_bootstrap.py:31` and `model_harness_runtime.py:112` use `production_learning`; `component_packs.py:607` and `omni_engine_catalog.py:363` read `creator_data`.
  - Front end (not mapped here): `ui/vme-client.js`, `vme-creator-workspaces.js` and the other `vme-*.js`, `creator-production-panel.js`, `finish-workspace.js`, `hosted-media-panel.js`, `artifact-client.js`, `media-library-*.js`, `media-picker.js`, `media-thumbnails.js`, `canvas-*.js`, `chat-canvas.js`.
- Calls:
  - `application_services` (binding, context and error types), `contract_spine.json_value`, `job_document_store` and `job_document_operation_projection` (durable operation documents), `product_operation_contracts` / `product_operation_identity` (operation ids, idempotency).
  - `product_artifacts` (the CAS: verify, put, read ranges, references) from almost every module.
  - `resource_governed_native_process`, `resource_contracts`, `global_resource_contracts`, `creative_resource_leases`, `gpu_inventory` (H2 admission and contained child processes for FFmpeg, ffprobe, FluidSynth).
  - `tts_application_services` through bindings (`tts.synthesize`, `tts.manage`, `tts.transcribe`), `tts_audio_core` (in-process audio edits), `audiogen` (algorithmic music), `component_packs` and `qualified_native_component` (FluidSynth), `optional_components`, `asr_choices`, `speech_verification`.
  - `provider_credentials` (hosted-media API keys), `model_hub_download_worker` (public-HTTPS handler), `python_environment_use`, `group_launch` (launch the hosted-media worker).
  - `browser_control`, `workspace_experiments`, `workspace_artifact_handoff`, `typed_artifact_plans`, `distro_containment` (canvas side).
  - `harness_event_store`, `workflow_delivery_origin`, `workflow_delivery_journal`, `model_harness_runtime`, `task_execution_authorization` (delivery and checkpoints).
  - `operation_debug_log` and `log_failure_note` (logs).
- Runs as: in the main AR server process inside the distro. The FFmpeg, ffprobe and FluidSynth runs are contained child processes started through the resource-governed runner (`cli.py:1813-1821`; the same runner object is shared by finished media, hosted media, speech, render and beats). The hosted-media worker is a separate Python child started with `python -m agent_rocko.hosted_media_worker` (`hosted_media_runtime.py:262`). The canvas preview starts a loopback HTTP server thread in the main process (`canvas_preview.py:286`). `media.audio` and the beat onset pass run in-process. `src/vme_core` is imported as a plain top-level package; a shim at the repo root (`vme_core/__init__.py`) loads `src/vme_core` in a source checkout.

## A video, end to end

From a request to a file, with the order of events. The same render step is used whether a person clicks Render or a model starts a production.

1. Request. A person works in the VME pages (`ui/vme-client.js`), or a model calls `application.vme.production`. Both reach the capabilities in `cli.py:2843-2865`. The model's recipe is described to it at `task_execution_authorization.py:462-472`.
2. Pictures and clips. Visual assets must already be artifacts in the CAS: made by Comfy or Omni, hosted media, an upload (`vme_media_upload.py:42`), or `ingest_media` (`vme_application_services.py:3307`). The production plan names them by `artifact_id` (`vme_production.py:529`, verified at `:530`).
3. Project. `build_vme_production_project` (`vme_production.py:325`) makes the `vme.project` document; `VmeApplicationAuthority.create_named` (`vme_application_services.py:1260`) saves it (`:1380`) through `AgentRockoVmeProjectStore.save_named` (`vme_project_store.py:1863`) to `<state>/projects/vme/named/<name>/project.json`. Editing afterwards goes through `execute` (`:1039`), which saves at `:694-701`.
4. Production plan (model path). `CreatorProductionRuntime.start` (`creator_production.py:372`) stores a durable row (`creator-productions.sqlite3`) holding the prepared plan, then `_work` (`:562`) walks the stages `project`, `setup`, `speech`, `review`, `render`, `complete`, saving a receipt after each so a restart resumes rather than redoes.
5. Speech sidecars. Narration text clips go to `VmeSpeechBatchRuntime` (`vme_speech_runtime.py:97`). Each item calls the TTS service (`submit`, `status`, `output_import`), then with captions `generate_srt`, `srt_import`, `timing_import` (`:304-319`). Result per clip: one audio artifact plus two sidecar artifacts (SRT, timing JSON). `placement_command` (`vme_speech_plan.py:116`) writes the clip and its `sidecars` map. Later, `collect_vme_tts_sidecars` and `validate_vme_tts_sidecar_manifest` (`vme_tts_sidecars.py:26`, `:56`) re-check on every render that each sidecar was produced by `agent-rocko.tts` for that audio.
6. Music sidecars. Music is not a sidecar to a clip. It is its own audio artifact placed on its own audio track (`vme_production.py:774`). If the project is beat-reactive, a beat map artifact plus a receipt artifact are attached as `beat_sources`, made by `vme.beats` (`vme_beat_analysis.py:1262`) and re-verified at render time (`vme_beat_artifacts.py`, called from `vme_render_runtime.py:1219`).
7. Review. The production waits at `awaiting_review` (`creator_production.py:665`) until `approve` with the current review token (`:894`). This is a producer checkpoint, not a perceptual check; the code records `perceptual_review: "required"` and the render result says `perceptual_review: not_run`.
8. FFmpeg compile. `VmeProjectRenderRuntime.analyze` (`vme_render_runtime.py:1161`) then `_execute` (`:1726`) call `compile_vme_ffmpeg_plan` (`vme_ffmpeg_compiler.py:2861`). Output: a plan with arguments, one filter graph, text files and a plan hash.
9. Render. The runtime runs FFmpeg through the resource-governed runner (`:1955`), with the filter graph passed as a script file. It needs the media tools (`AR_FFMPEG_EXECUTABLE`, `AR_FFPROBE_EXECUTABLE`, default `ffmpeg` and `ffprobe`, read at `cli.py:1825-1828`) and a resource broker.
10. Persist and deliver. `_persist` (`:1462`) saves the MP4 and the receipt in the CAS; the operation becomes `completed`. `RenderCompletionDelivery._deliver` (`render_completion_delivery.py:149`) posts the notice to the originating chat; `ProductionStageDelivery` (`production_stage_delivery.py`) returns the checkpoint to the model. The file is then visible in the media library and playable through the artifact content route.

## The media library

- There is no separate media database. The "media library" is the shared artifact store `ProductArtifactStore(<state>/artifacts)` (`cli.py:1686`; the class is in `product_artifacts.py`, not in this area). Every file any engine finishes is registered there with `put_bytes` or `put_file` (`product_artifacts.py:1355`, `:1390`), carrying a `producer` (for example `agent-rocko.vme.render`, `media.hosted`, `agent-rocko-media-finish`), an operation id, a job id, parent artifact ids, provenance and metadata. Examples in this area: `vme_render_runtime.py:1489`, `hosted_media_runtime.py:350`, `vme_application_services.py:3415`.
- Display name rule: `media_name` (`media_library_filters.py:16`) takes the first usable of `metadata.display_name`, `title`, `label`, `filename`, `provenance.descriptor.filename`, skipping names that are just a hash; otherwise the artifact id.
- Listing and filtering: capability `artifacts.read`, action `media_page` (`product_application_services.py:750`) calls `ProductArtifactStore.enumerate_media_page` (`product_artifacts.py:2994`). Filters: free-text `query`, media `family` (audio, video, image, text, data, other), `source` (producer substring), `subdir`, name `prefix`, `prompt_id`, `since`, `sort` (newest, oldest, name, size), plus the caller's own `tag`, `collection` and `pinned` from the per-person curation overlay. The SQL for the metadata filters is built by `media_sql_filters` (`media_library_filters.py:57`); the same name rule exists in SQL (`NAME_SQL`) and in Python so paging and the browser agree. Paging is keyset (after an artifact id) with page limit 24 by default and revision guards (`expected_artifact_inventory_revision`, `expected_curation_revision`).
- Inspection: `artifacts.read` `image_validate` (`image_artifact_validation.py:22`), `media.finish` modes `measure_loudness` and `extract_frame` (`media_inspection.py`, run by `finished_media_runtime.py`), and `media_probe_facts` on render and finish results. A model looks at its own extracted frame through `FinishedMediaRuntime.owned_completed_image` (`:765`).
- Serving to pages: artifact reads return the manifest plus a `transfer` block naming `/api/v1/artifacts/<id>/content` with range reads (`product_application_services.py:727-748`). Pages use `ui/artifact-client.js` (`media_page`), `media-library-view-model.js`, `media-library-controls.js`, `media-picker.js`, `media-thumbnails.js`.
- Adding user files: browser uploads go through `vme.media_upload` or `ingest_media` (size, hash and type signature checked: `_decode_inline_media`, `vme_application_services.py:310`).

## Hosted media

- Meaning: AR's own wrapper for paid first-party image and video APIs from OpenAI and xAI (`PROVIDER_ROOTS`, `hosted_media_contracts.py:17`: `https://api.openai.com/v1`, `https://api.x.ai/v1`). It uses saved provider API keys and explicitly refuses CLI subscriptions (`cli_subscription_accepted: False`, `:40`). The request must carry `billing_confirmed: true` (`:80`). Image: OpenAI `gpt-image-*`, xAI `grok-imagine-image*` (generate and edit). Video: xAI only (`grok-imagine-video`, `-1.5`; generate, image to video, reference to video, edit, extend); OpenAI video is marked retired (`:49`).
- Sending a job (`media.hosted`, `hosted_media_application_services.py:17`): `review` (no effects) then `submit` with an idempotency key. `HostedMediaRuntime.submit` (`hosted_media_runtime.py:136`) normalises the request, derives a stable operation id from owner and key, checks the saved key exists, limits (2 active, 64 stored), saves a durable job document in `<state>/hosted-media/jobs.sqlite3` and starts a thread.
- The thread (`_run`, `:215`) pins the input artifacts, copies verified inputs into `<state>/hosted-media/<job>/attempt-N/inputs`, probes video inputs, writes `request.json`, and runs `python -m agent_rocko.hosted_media_worker --job-root <attempt folder>` through the resource-governed runner under H2 admission (network budget set at `:202-204`).
- The worker (`hosted_media_worker.py:48`) reads the API key itself from the credential vault, uploads inputs (xAI files API), submits, polls video jobs every 5 s with bounded retries of GETs only, downloads the result (xAI assets are re-checked against `x.ai` hosts and fetched without the key; `hosted_media_transport.py:178`), writes `result.json` with hashes, and deletes uploaded remote files. A POST is never replayed (`hosted_media_transport.py:1`).
- Fetching the result: back in `HostedMediaRuntime._import` (`:305`), each output is checked against its receipt (size, hash, image decode or ffprobe), stored in the CAS with `producer="media.hosted"` and referenced; the job becomes `completed` with `artifact_ids`. Uncertain outcomes become `indeterminate`; `resume` can re-poll a saved video request id or re-import saved output without paying again; `cancel` only stops local waiting, and the provider job may still run and bill (`hosted_media_contracts.py:71`).

## The canvas

- What it is: a small durable whiteboard owned by one agent capsule (and tied to a session, and optionally an operation and project). It holds references, not content: nodes of kind `artifact`, `document`, `note` or `url` with position and size, edges, groups and a viewport. Limits (`canvas_contracts.py:15-28`): 512 nodes, 2048 edges, 128 groups, 2 MiB snapshot. Each change is a revision with a change token and an event.
- Where it is stored: one SQLite file, `<state>/canvases/canvases.sqlite3` (`cli.py:2344`), with tables `canvases`, `canvas_nodes`, `canvas_edges`, `canvas_groups`, `canvas_group_nodes`, `canvas_events`, `canvas_commands`, `canvas_artifact_links`, `canvas_artifact_outbox` (`canvas_authority.py:224-341`). Artifact nodes pin their artifact in the CAS through the outbox so the file is kept while the canvas refers to it. Retention caps: 1024 canvases per owner, 2048 events and 4096 commands kept (`:51-58`).
- Who can change it: only through `canvases.manage` (`canvas_application_services.py:225`): `create` and `create_current` (an agent caller only), `apply` (nodes, edges, groups, name, viewport; needs the current revision and change token), `transition` (active, archived, deleted), `attach` (a CAS artifact or a reviewed workspace file), and the preview actions. Reads are `canvases.read`. Every call is authorized by the hook in `cli.py:2305-2342`: `system`, the owning capsule itself, or a principal holding an explicit grant for `read_content`, `publish_content` (create and apply) or `control_lifecycle` (transition) from the agent graph. For grants, a principal id starting `first-party-ui:` counts as the user, `capsule/<id>` counts as that capsule, and any other id counts as a user grantee of that id.
- Live preview (`canvas_preview.py`): `preview.publish` stores a manifest of selected, hash-checked workspace files as an artifact and attaches it as a node; `preview.open` starts a loopback HTTP server serving only those bytes under a random path prefix with a strict content-security policy, and has the shared browser open it (max 4 sessions, 900 s lifetime, `:32-33`); `interact` and `view` let an agent or the page use and look at it.

## Where its data lives at run time

State root is `composition.state_root` (`AR_STATE_ROOT`, default `/var/lib/agent-rocko` on Linux, `<source>/state` on Windows; `cli.py:696-731`). All paths below are relative to it.

User data (keep):
- `projects/vme/current_project.json`, `projects/vme/named/<name>/project.json` and `.bak.1` to `.bak.3`, `projects/vme/project-inventory.json`, `.project-inventory-namespace` (`vme_project_store.py:1084-1090`).
- `artifacts/` (blobs plus the SQLite index; the media library, the rendered videos and receipts) and its `artifacts/temporary` folder, which is disposable (`product_artifacts.py:438`).
- `canvases/canvases.sqlite3`.

Durable records (operation history; kept, but regenerable or prunable as test data):
- `jobs/vme-application.sqlite3` (project commands, event stream), `jobs/media-uploads/` (staging, 24 h expiry), `jobs/vme-render-operations.sqlite3`, `jobs/vme-beat-operations.sqlite3`, `jobs/vme-audio-operations.sqlite3`, `jobs/vme-speech-batches.sqlite3`, `jobs/creator-productions.sqlite3`, `jobs/finished-media-operations.sqlite3`, `jobs/media-audio-operations.sqlite3` (`cli.py:1790-1881`, `:2024`), `jobs/creative-resource-leases.sqlite3` (shared with other creators).
- `hosted-media/jobs.sqlite3`, `hosted-media/.owner` (single-owner lock) and `hosted-media/hosted-<id>/attempt-N/` (inputs, `request.json`, `progress.json`, `result.json`, outputs; cleared after a successful import).

Disposable:
- `artifacts/temporary/vme-render-<hash>.mp4` and `.work` folders (removed in `_execute`'s `finally`, `vme_render_runtime.py:2182-2211`), and the per-attempt hosted-media working files.
- Process logs of native runs: `<log_root>/media-native` (`cli.py:1818`).

Packaged read-only data: `src/agent_rocko/creator_data/*` and `src/vme_core/contracts/render_contract.v2.json`.

## Settings and switches

- Environment: `AR_FFMPEG_EXECUTABLE` and `AR_FFPROBE_EXECUTABLE` (`cli.py:1825-1828`, `:1856-1859`, `:1878-1880`; defaults `ffmpeg`, `ffprobe`); `AR_STATE_ROOT` (`vme_project_store.py:1100`, `cli.py:696`). I found no other environment variable in these modules.
- Per project (`output` block of the project, validated in `vme_video_encoders.py:53-69` and `vme_project_store.py:531`): `acceleration` (`cpu`, `auto`, `gpu`), `video_encoder`, `gpu_device`, `gpu_index`, `cpu_fallback`, `threads` (0 means one thread), `fit_mode`, `scale_quality`, `fps_interpolation`, `width`, `height`, `fps`.
- Per production plan (`creator_production.py:276`): `render` (boolean), `timeout_seconds` (30 to 7200), `captions`, `normalize_narration`, `setup` (existing or a dedicated Speech worker), `speech` options.
- Hosted media request: `timeout_seconds` 60 to 3600, `billing_confirmed` (must be true), provider, model, mode, `settings` (`hosted_media_contracts.py:75-141`). Scope `media:hosted:manage-all` lets a caller see other owners' jobs (`hosted_media_application_services.py:22`).
- Fixed numbers that act as limits (not user settings): render worker 1 and queue 3 (`vme_render_runtime.py:93-95`), beat analysis timeout 360 s (`vme_beat_analysis.py:101`), hosted media 2 active and 64 stored (`hosted_media_runtime.py:31-32`), one production at a time and 100 records (`creator_production.py:386`, `:428`), one Speech batch at a time and 100 retained (`vme_speech_runtime.py:31`, `:126`), 2 active uploads (`vme_media_upload.py:25`), canvas preview sessions 4 (`canvas_preview.py:32`), `media.audio` one operation at a time (`media_audio_application_services.py:785`).
- Availability switches the code reports: `vme.render` is `degraded` when the resource broker, ffmpeg or ffprobe is missing, the runtime is shutting down or its worker failed (`vme_render_runtime.py:978-996`, status at `vme_application_services.py:3914`); `media.finish` and `media.audio` report their blockers; `vme.transcription` needs the shared transcription component.

## Tests

- `tests/foundation`: about 93 files named `test_vme_*`, `test_canvas_*`, `test_creator_*`, `test_finished_media_*`, `test_hosted_media_*`, `test_media_*`, `test_production_stage_*`, `test_render_completion_delivery`, `test_model_images*`, `test_image_artifact_validation`, plus related ones such as `test_workflow_render_completion_delivery`, `test_mediated_canvas_handoff`, `test_task_canvas_permissions`, `test_vision_own_media_frames`.
- `src/agent_rocko/self_build_tests`: 9 files (`test_finished_media_immutability`, `test_finished_media_numeric_limits`, `test_finished_media_schema_version`, `test_media_integration`, `test_media_page_filters`, `test_media_search_escape`, `test_vme_project_numeric_validation`, `test_vme_subtitle_overflow`, and `media_integration.mjs`).
- `tests/ui`: about 33 node tests (`vme-*.test.mjs`, `canvas-*.test.mjs`, `chat-canvas`, `creator-*`, `finish-workspace`, `hosted-media-panel`, `media-*`, `saved-project-production`).
- `tests/browser`: `qualify_live_vme_media_flow.py` and `seed_media_library.py` (live qualification scripts, not unit tests).

## Things that looked off

- `src/agent_rocko/production_learning.py` (whole file): the name matches the creator "production" family but the file records model-turn learning trajectories for the harness (confirmed, read; used by `harness_bootstrap.py:715`). It belongs with the learning code. Also `production_self_build.py` sits in the same folder under the same prefix and is not in this skeleton (name only; not opened).
- Three near-copies of the same machinery (confirmed by reading class lists and bodies): `_CombinedCancellation` is defined separately in `vme_render_runtime.py:248`, `vme_beat_analysis.py:126` and `finished_media_runtime.py:454`; four "operation authority" classes (`VmeRenderOperationAuthority`, `VmeBeatOperationAuthority`, `VmeAudioOperationAuthority`, `MediaAudioOperationAuthority`) repeat the reserve, require_owned, transition and project pattern; `_text`, `_identifier`, `_canonical_hash` helpers are copied per module.
- Cross-module reach into private members (confirmed): `vme_application_services.py:3815-3817` reads `runtime._condition`, `_active`, `_queued`; `render_completion_delivery.py:170-171` reads `render._condition`; `creator_production.py:19`, `:234`, `:251` import `_clip_duration`, `_clip_start`, `_selector`, `_identifier`; `production_stage_delivery.py:57-59` calls `producer._lock`, `_load`, `_active`; `vme_speech_runtime.py` calls `authority._expected`. A rename inside one module can break the others silently.
- `vme_speech_runtime.py:244`: `created_at_ns=1` is a fixed placeholder when pinning speech artifacts (confirmed). Other pins use the real operation time (`vme_render_runtime.py:1587`).
- `finished_media_application_services.py:116-123`, `:281-287`: the `include_vme_compatibility_alias` path that registers the generic finisher under `vme.render` is off in the product (`cli.py:2687`), so it is only for older in-process callers (confirmed). Candidate dead code.
- `vme_ffmpeg_compiler.py:2868`, `:3135`: `font_paths` and the `required_file_bindings` machinery are built but `vme_render_runtime.py` never passes `font_paths` (confirmed by search), so text uses `font='<family>'` and depends on whatever fontconfig finds in the distro. Not a bug by itself, but a missing font would change text silently.
- Fixed provider facts in code: `hosted_media_contracts.py:39` (`reviewed_on` 2026-09-27), the model lists, and `:49` ("Sora and the Videos API were retired on 2026-09-24"). These go stale and need a source change to update (confirmed).
- Fixed limits that do not adapt at run time: render worker 1 and queue 3, beat timeout 360 s, hosted media 2 active, one creator production at a time, canvas preview 4 sessions (confirmed, listed above). The memory note says AR limits should open dynamically.
- Start-up risk (suspected, not traced into `cli.py`): `VmeProjectRenderRuntime.__init__` calls `_reconcile_abandoned_operations` (`vme_render_runtime.py:756`), which raises `VmeRenderRuntimeError` if any saved operation cannot be reconciled (`:807-810`). Whether `cli.py` catches that is not checked here.
- `vme_project_store.py:1094-1100`: the project store defaults to `<cwd>/state` on Windows but `cli.py:696-731` defaults to `<source>/state`; they agree only when `AR_STATE_ROOT` is set or the working directory is the source root (suspected, matters only for a Windows development run).
- `hosted_media_worker.py:56`: the worker's `cancelled` check is `lambda: False`; stopping relies entirely on the process runner killing the child (stated in the module docstring, confirmed).
- `component_application_services.py:88`, `:762` reuses `VmeMediaUploadError` to translate errors, so a component service depends on a VME module (confirmed import; the reason was not traced).
- `src/agent_rocko/creator_data/` holds only YuE2 music engine data (confirmed), although its name suggests "creator" video data; it is read by the component pack and Omni catalog code, not by the video code.
- Root-level `vme_core/__init__.py` (outside this skeleton) is a shim that re-loads `src/vme_core`; `audiogen/` and `tts_audio_core/` at the root look to be the same kind of shim (seen only in a listing for those two).
