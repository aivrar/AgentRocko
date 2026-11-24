# A12 Pictures and voice

Area covered: ComfyUI inside AR (the private supervisor, workflows and templates, extensions and custom nodes, model bindings, placement, previews, delivery of results) and speech (the TTS engines and their registry, jobs and their lifecycle, placement and resource admission, post-processing and verification, transcription, the TTS route through shared ingress). 72 files under `src/` (about 33,500 lines) plus two engine folders at the repo root, `engines/comfy` and `engines/tts_server`.

Checked against the checkout at `E:\AgentRocko` on 2026-11-23. Nothing was run. Where a line says "(from docstring)" or "(from name)" I did not open the code body.

## In one paragraph

This area lets AR make pictures and speech. For pictures, AR starts a private copy of the open-source ComfyUI program as its own process (listening only on this machine), sends it picture-making graphs, watches the job, copies the finished image into AR's content-addressed artifact store, and tells the chat that the picture is ready. For speech, AR runs a private "TTS gateway" process (an adapted copy of an older stand-alone text-to-speech server) that starts one worker process per loaded voice model, cuts the text into chunks, has the worker speak each chunk, cleans and joins the audio, optionally checks it with a speech recognizer (Whisper or Underdog), and hands back a finished audio file. The same gateway also transcribes audio to text. In both cases the main AR server never touches the engine directly: every request goes through a typed "application service" (`comfy.workflows`, `comfy.manage`, `tts.synthesize`, `tts.manage`, `tts.transcribe`) that checks the request, records a durable operation, books GPU/CPU/RAM with the resource broker, and only then calls the engine over loopback HTTP.

## How it works

Wiring at start-up (in `src/agent_rocko/cli.py`, the `serve` command):

1. `cli.py:1882` builds `ComfySupervisorDirectory.from_environment(...)` (owns the ComfyUI processes); `cli.py:1896` builds `ComfyWorkflowRuntime` over a durable store `state/jobs/comfy-operations.sqlite3`; `cli.py:1908` builds `ComfyWorkflowCatalog` over `state/jobs/comfy-workflow-catalog.sqlite3`.
2. `cli.py:2144` builds `AgentRockoRuntimeSupervisor.from_environment(...)` (`src/agent_rocko/runtime_supervisor.py:82`, not in this share), which owns the TTS gateway process. It is started at boot only if `AR_ENABLE_EMBEDDED_ENGINES` is on (`cli.py:254`, `cli.py:2150`); otherwise it starts on demand.
3. `cli.py:2638` builds `ComfyCompletionDelivery`; `cli.py:2647` calls `build_comfy_application_service_bindings` (capabilities `comfy.manage`, `comfy.workflows`); `cli.py:2671-2682` adds the `comfy.bridge` binding (only when the ingress is loopback HTTP with a port); `cli.py:2702` calls `build_tts_application_service_bindings` (capabilities `tts.manage`, `tts.synthesize`, `tts.transcribe`) over `state/jobs/tts-application-operations.sqlite3`.

Path 1, a picture (details in "A picture, end to end"):

1. A caller invokes `comfy.workflows` action `compile` or `submit` (`comfy_application_services.py:610`, `:678`, `:897`). A readable "plan" of nodes and named sockets is turned into a ComfyUI API graph by the pure compiler `compile_comfy_symbolic_plan` (`comfy_symbolic_compiler.py`) against the live `/object_info` of the chosen instance (`comfy_workflow_runtime.py:2335`).
2. ComfyUI must already be running. `comfy.manage` action `start` (`comfy_application_services.py:498`) calls `ComfySupervisorDirectory.start` (`comfy_private_supervisor.py:1699`) then `ComfyPrivateSupervisor.start` (`:777`), which reserves a private-worker record, asks the global resource broker for CPU/RAM/VRAM, spawns `python main.py --listen 127.0.0.1 ...` (`:596`, `:815`), waits until `/system_stats` answers, and marks it ready.
3. `ComfyWorkflowRuntime.submit` (`comfy_workflow_runtime.py:2388`, `_submit_fenced` `:2435`) validates the graph, binds input artifacts, renames save nodes to operation-owned names, applies an optional GPU placement plan, books a resource lease, writes a durable operation document, stages input files, then posts the prompt to ComfyUI (`:2711`).
4. `refresh` (`:2886`) polls ComfyUI history; on success `_complete` (`:3016`) streams every output into a temporary file, checks the media signature (PNG header/trailer for images), stores it with `artifact_store.ensure_file` (producer `comfyui`, id `sha256:<hash>`), pins it to the operation, writes the final receipt, and releases the leases and private copies.
5. For chat-originated jobs, `ComfyCompletionDelivery` (`comfy_completion_delivery.py:62`) later appends a small "picture ready" notice event to the chat (`:195`).

Path 2, a voice clip (details in "A voice clip, end to end"):

1. A caller invokes `tts.synthesize` action `submit` (`tts_application_services.py:2286`, `:2327`). The request is checked and planned without side effects by `plan_tts_synthesis` (`tts_static_planning.py:975`) using the per-engine table in `tts_engine_registry.py`.
2. `_guarded_effect` (`tts_application_services.py:1171`) reserves a durable operation (`TtsApplicationOperationAuthority.reserve`, `:495`), admits resources (`admit_tts_resources`, `:764`) and POSTs `/api/tts/<model>/submit` to the gateway (`:2391`).
3. The gateway (`engines/tts_server/server/tts_api_server.py:2399`) creates a job, starts a pipeline thread (`_run_pipeline`, `:3418`) that makes sure a worker process for that engine is loaded, speaks each chunk through the worker's `/infer` (`tts_worker.py:2585`), post-processes and optionally verifies it, assembles and converts the audio, and optionally writes subtitles.
4. The main server then imports the finished file with action `output_import` (`tts_application_services.py:2802` and `import_private_artifact` `:1075`): download from the gateway, check the media signature, store as artifact (producer `agent-rocko.tts`), and tell the gateway to drop its private copy.

Path 3, a transcription: `tts.transcribe` action `transcribe` (`tts_application_services.py:2920`) -> `TranscriptionOperations.transcribe` (`tts_transcription_operations.py:295`) uploads the audio artifact to the gateway `/api/transcribe/upload` (`tts_api_server.py:5345`), which hands it to the Whisper worker (`tts_worker.py:2438`); the JSON result is stored as an artifact.

## Where to start reading

1. `src/agent_rocko/comfy_application_services.py:244` `build_comfy_application_service_bindings`: every picture action a caller can ask for (35 `comfy.manage` actions at `:233`, 25 `comfy.workflows` actions at `:223`) and how each is dispatched.
2. `src/agent_rocko/comfy_workflow_runtime.py:1571` `ComfyWorkflowRuntime`: the durable life of one picture job (`submit` `:2388`, `refresh` `:2886`, `_complete` `:3016`, `cancel` `:3495`).
3. `src/agent_rocko/comfy_private_supervisor.py:376` `ComfyPrivateSupervisor` and `:1119` `ComfySupervisorDirectory`: how a ComfyUI process is launched, resourced, adopted after a restart and stopped.
4. `src/agent_rocko/tts_application_services.py:730` `build_tts_application_service_bindings`: the speech front door (`manage` `:1613`, `synthesis` `:2286`, `transcription` `:2920`, `_guarded_effect` `:1171`).
5. `src/agent_rocko/tts_engine_registry.py:58` `TTS_ENGINES`: one table entry per speech engine; everything else (planning, capacity, precision, ASR choices) derives from it.
6. `engines/tts_server/server/tts_api_server.py:3418` `_run_pipeline` and `engines/tts_server/server/tts_worker.py:2585` `api_infer`: what really happens inside the gateway and a worker.
7. `src/agent_rocko/runtime_supervisor.py:480` `_start_locked` (outside this share): how the gateway process is started.
8. `src/agent_rocko/cli.py:1882-1913` and `:2638-2727`: where all of this is wired together.

## Every file

All paths are under `src/` and relative to `E:\AgentRocko`. Line counts are from the skeleton.

### Pictures: running ComfyUI

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/comfy_private_supervisor.py` | 1977 | Launch, resource booking, adoption after restart, stop and per-instance file layout for private ComfyUI processes. `ComfyLaunchConfiguration` (`:180`) is the strict start request; `ComfyPrivateSupervisor` (`:376`) owns one process; `ComfySupervisorDirectory` (`:1119`) is the in-process handle table and also stages inputs, cleans outputs, and fronts extension changes. Port pool 18388-18399 (`:60`). |
| `src/agent_rocko/optional_comfy_runtime.py` | 91 | Binds a ComfyUI instance to one verified source tree and Python interpreter (the bundled one, or the one from the optional component `omni.comfyui`) and holds durable "in use" claims so that component cannot be changed under a running worker. |
| `src/agent_rocko/comfy_start_options.py` | 343 | The closed list of ComfyUI start-up switches AR allows (grouped catalog, JSON schema, normaliser, argv builder) and a check against the installed `main.py` flags. |
| `src/agent_rocko/comfy_api.py` | 1696 | Bounded client for one loopback ComfyUI (`ComfyPrivateApiClient` `:1185`: `/system_stats`, `/object_info`, `/prompt`, `/queue`, `/history`, `/interrupt`, `/free`, output download) plus the workflow validator `validate_comfy_api_workflow` (`:942`), node and model catalog search, and media-signature checks. Never forwards arbitrary paths. |
| `src/agent_rocko/comfy_workflow_runtime.py` | 3977 | The durable picture-job engine: `ComfyWorkflowRuntime` (`:1571`) with compile, submit, wait, refresh, cancel, preview, queue observations, history, free-memory, and the resource-lease reconcile loops. Also PNG inspection helpers, the operation-document validators, and `PrivateWorkerComfyInstanceProvider` (`:771`). |
| `src/agent_rocko/comfy_completion_delivery.py` | 275 | Scans finished Comfy jobs that came from a chat message and appends one validated "picture ready" notice event to that chat, once, with an exact origin check. |
| `src/agent_rocko/comfy_output_ownership.py` | 47 | Gives the save nodes of one job operation-specific file-name prefixes (`ar-output-<hash>/...`) so AR can tell which output files are its own and delete them after import. |
| `src/agent_rocko/comfy_preview.py` | 144 | On-demand look at ComfyUI's live sampling preview image (bounded: 1 MiB, 1 MP, 4 readers) for one running job; writes nothing. |
| `src/agent_rocko/comfy_input_media.py` | 34 | Table of the native ComfyUI loader nodes (`LoadImage`, `LoadImageMask`, `LoadAudio`, `LoadVideo`) and the media types and size limits (512 MiB each, 2 GiB per job) AR will stage as inputs. |
| `src/agent_rocko/comfy_bridge.py` | 361 | Lets four AR-provided ComfyUI nodes (`OmniChat`, `OmniDescribe`, `OmniTranscribe`, `OmniTTS`) call back into AR: issues a per-process credential file, and serves the `comfy.bridge` capability that forwards each node's request to the Omni generation service. |

### Pictures: building and reusing workflows, models, templates, placement

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/comfy_application_services.py` | 1189 | The front door: `build_comfy_application_service_bindings` (`:244`) makes `comfy.manage` (start/stop, instances, model bindings, node and model search, extension actions) and `comfy.workflows` (analyze, compile, submit, wait, status, preview, queue, catalog, templates, placement). Every field is checked; errors are mapped to `comfy.*` codes by `_translate` (`:174`). |
| `src/agent_rocko/comfy_symbolic_compiler.py` | 509 | Pure compiler from a readable plan (nodes by key, named sockets) to a ComfyUI API graph, validated against the live node schemas; assigns the transport ids itself; does no I/O. |
| `src/agent_rocko/comfy_workflow_catalog.py` | 1487 | Durable catalog of reusable workflows: graph bytes live in the artifact store (media type `application/vnd.agent-rocko.comfy-workflow+json`), this keeps names, tags, revisions and search over them (`save`, `get`, `list`, `search`, `delete`, `events`, `recover_pending_references`). |
| `src/agent_rocko/comfy_workflow_parameters.py` | 453 | Pure "fill in the blanks": copies a catalog graph, applies named scalar bindings, re-validates, and returns the result with every effect flag false (nothing submitted or saved). |
| `src/agent_rocko/comfy_workflow_recovery.py` | 589 | Crash-recovery journal (from docstring and method names) for the artifact references the catalog pins when it saves or deletes a workflow, so an interrupted save can be completed or undone. |
| `src/agent_rocko/comfy_requirements.py` | 55 | Read-only report for an analysed graph: which node types and model files it needs, and which bound or downloaded models have the same file name. Changes nothing. |
| `src/agent_rocko/comfy_model_bindings.py` | 266 | Single-copy "bind" of a verified Hub download into ComfyUI's model folders by hard link (never a copy), with a JSON receipt per binding; also unbind and inventory. Falls back to a pin on the model volume when a hard link across volumes is not possible. |
| `src/agent_rocko/comfy_model_catalog.py` | 94 | Turns the ComfyUI-Manager model list into review hints for the existing Hub download path; never runs pip or Manager code. |
| `src/agent_rocko/comfy_templates.py` | 193 | Lists the workflow templates installed as Python distributions (`comfyui-workflow-templates*`) and the model sources they declare (Hugging Face URLs only); reads manifests, imports nothing. |
| `src/agent_rocko/comfy_template_export.py` | 457 | Converts a UI-format template to an API graph by driving ComfyUI's own web front-end in AR's browser-control runtime (read-only routes), and records the exact package identities used. |
| `src/agent_rocko/comfy_placement.py` | 1095 | Plans which GPU each model, text encoder and VAE of a graph should sit on (policy modes single/auto/manual), then rewrites a copy of the graph to route nodes to `primary`/`auxiliary:N` devices. Adapted from Omni Studio; contains tuned estimates for specific video models (HuMo, LTX). |

### Pictures: extensions (custom nodes) and the preserved Omni nodes

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/comfy_extensions.py` | 275 | Inventory of the custom nodes in ComfyUI's writable state folder and review/apply of enable, disable (`.disabled` suffix) and lifecycle operations. Imports and runs no extension code. |
| `src/agent_rocko/comfy_extension_catalog.py` | 236 | Reads the public ComfyUI-Manager registry (two JSON files from `raw.githubusercontent.com/.../main/`, 16 MiB cap, 6 hour cache) over pinned public HTTPS to search extensions by name or node class. A registry entry is a claim, not trust. |
| `src/agent_rocko/comfy_extension_acquisition.py` | 249 | Downloads one pinned public extension archive and extracts regular files only into an owned staging folder (caps: 32 MiB archive, 256 MiB tree, 4096 entries). The result is only a review candidate. |
| `src/agent_rocko/comfy_extension_worker.py` | 66 | The small program (`python -m agent_rocko.comfy_extension_worker --job-root <folder>`) that does the acquisition in its own process with a fixed 180 second deadline and writes `progress.json` / `result.json` / `failure.json`. |
| `src/agent_rocko/comfy_extension_jobs.py` | 293 | Durable "prepare an extension" jobs: validates the request, runs the worker through the shared owned-process runner, and lists, cancels, reads and removes preparations. |
| `src/agent_rocko/comfy_extension_dependencies.py` | 289 | Reads an extension's declared Python requirements (without importing it) and compares them with the running shared Python environment; reports blockers, never installs. |
| `src/agent_rocko/comfy_extension_publication.py` | 440 | Transactional replacement of the custom-node tree with a recoverable previous copy (review, apply, recover, rollback, discard). A pending marker (`pending.json`) blocks ComfyUI start until recovery finishes. |
| `src/agent_rocko/comfy_extension_verification.py` | 102 | After an install and a restart, checks that the declared node classes are registered in the exact running ComfyUI instance. Does not run the nodes or load weights. |
| `src/agent_rocko/comfy_custom_node_payload.py` | 391 | Hash-verifies the preserved Omni bridge nodes under `engines/comfy/preserved/` against `config/product/comfy-custom-node-payload.json` (status `qualified`) and exposes them to ComfyUI as an extra custom-node path. Refuses any file not listed in the manifest. |

### Speech: engine table, planning, capacity

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/tts_engine_registry.py` | 1902 | Pure data: `TTS_ENGINES` (`:58`), 34 entries (32 speech engines, 2 recognizers) with weights layout, VRAM estimate, text limit, timeout, default parameters, audio profile, adapter name, parts. Read-only helpers `engine`, `engine_table`, `engines_with`, `asr_backend_ids`; `_validate` runs at import. |
| `src/agent_rocko/tts_static_planning.py` | 1216 | Side-effect-free request planning shared by the public API and the engine: field limits, text normalising and model-aware chunking, voice and reference checks, the versioned contract catalog (`TTS_SYNTHESIS_CATALOG_VERSION` 1.9.2), and `plan_tts_synthesis` (`:975`). Limits: 100,000 characters, 500 chunks. |
| `src/agent_rocko/tts_placement.py` | 350 | Pure planner that decides which device holds each part of a speech engine (whole engine on the freest GPU, then split parts across GPUs and CPU, then whole-CPU for engines marked `cpu_fallback`). Used by the preview and by the engine's real admission. |
| `src/agent_rocko/tts_capacity_preflight.py` | 61 | Read-only "would this model fit?" review using the same planner and the live GPU list (reserve from `TTS_SERVER_GPU_RESERVE_GB`, default 1.5). |
| `src/agent_rocko/tts_precision.py` | 25 | Which precisions (auto, fp16, bf16, fp32) an engine accepts and the memory factor (fp32 counts double). |
| `src/agent_rocko/asr_choices.py` | 57 | One map of recognizer choices (Whisper tiny/base/small/medium/large/turbo plus Underdog) with component ids and memory estimates; keeps old receipt size names replayable. |
| `src/agent_rocko/speech_verification.py` | 98 | Language rules for recognizers, `asr_language_for_synthesis`, and `transcript_similarity` (character-based for Chinese/Japanese/Korean/Thai, word-based otherwise) used to check generated speech against its text. |
| `src/agent_rocko/tts_dependency_locks.py` | 601 | No-effect status of each engine's dependency and component-pack lock, read from `config/product/tts-engine-lock-status.json`. No importer found in `src/agent_rocko` other than tests (see "Things that looked off"). |

### Speech: front door, private gateway client, transcription

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/tts_application_services.py` | 3214 | The speech front door: `TtsApplicationOperationAuthority` (`:366`) keeps one durable record per operation (schema `creator.tts.operation`); `build_tts_application_service_bindings` (`:730`) makes `tts.manage` (51 actions at `:719`), `tts.synthesize` (13 actions at `:711`) and `tts.transcribe` (2 actions at `:706`). Handles idempotency, resource admission, gateway start-on-load, stop rules, artifact import, and error mapping (`_translate` `:3165`). |
| `src/agent_rocko/tts_private_api.py` | 835 | Strict loopback HTTP client for the gateway (`TtsPrivateApiClient` `:166`): JSON requests (64 MiB cap), streamed download (8 GiB cap), audio upload, ordered VibeVoice reference upload. Refuses any non-loopback host and AR's own public port 10190. |
| `src/agent_rocko/tts_transcription_operations.py` | 458 | Durable, owner-checked transcription operations with a retained-result protocol (submission ids tied to the gateway generation), recovery without re-uploading, transcript stored as a JSON artifact (producer `agent-rocko.tts.transcription`). |
| `src/agent_rocko/speech_effect_wait.py` | 88 | Retry only when a worker explicitly says "speech_resource_deferred" before any native work started; 30 second overall wait with 0.25 to 2 second back-off. Used inside the gateway and workers. |

### Speech: helpers that run inside the gateway and workers

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/speech_worker_resources.py` | 522 | Resource booking for speech worker processes against the global broker: base slot reserved by the parent before launch (`SpeechWorkerLaunch` `:145`), each model/cache load reserved by the child (`SpeechWorkerResources` `:264`), cleanup of stopped workers' leases, `SpeechEffectDeferred`. Memory figures are estimates, not OS limits. |
| `src/agent_rocko/speech_postprocessing.py` | 34 | `speech_postprocessing_scope`: one CPU lane (1000 millicores) per pipeline for audio finishing so inference of other chunks stays concurrent; failures become `SpeechPostprocessingUnavailable`. |
| `src/agent_rocko/speech_precision.py` | 25 | `load_local_whisper`: loads authorised Whisper weights with FP32 norms and FP16 matrices on CUDA (CPU stays FP32). |
| `src/agent_rocko/speech_native_runtime.py` | 57 | Finds and verifies the managed `libaudiocpp.so.0` of the optional component `tts.audiocpp` (used by the Drama engine) and keeps a shared read lease for the life of the process. |
| `src/agent_rocko/speech_cache.py` | 121 | Review-then-delete of disposable speech caches (`tmp`, `numba`, `triton`, `cuda`, `torchinductor`, `matplotlib` under `<cache>/tts`), only while the supervisor holds quiescence; refuses links and incomplete scans. |
| `src/agent_rocko/tts_diagnostics.py` | 64 | Bounded, redacted tail of the gateway log (`read_speech_log`) and pruning of old `worker_*.log` files (keep 50). |

### Speech: the shared-ingress job lifecycle chain (only reachable from `legacy_api.py` and tests)

These 21 files (about 5,275 lines) build typed, durable, restart-safe TTS submissions through the shared ingress gateway and the contract spine. In the product's `serve` path nothing imports them (`cli.py` has no reference); the live speech path is `tts_application_services.py`. Only `legacy_api.py` re-exports them. See "Things that looked off".

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/shared_ingress_tts.py` | 364 | Composes the typed TTS adapters (dry run, submit, discover, devices, schema, artifact metadata/bytes, job status, cancel) behind the shared-ingress gateway after resolving an exact route. |
| `src/agent_rocko/shared_ingress_tts_restart.py` | 109 | One typed dispatch of a durable TTS restart through the shared ingress (from docstring). |
| `src/agent_rocko/tts_route.py` | 121 | Resolves one committed, unexpired TTS capability registration by exact build, instance and capability identity over listener-authority state. |
| `src/agent_rocko/tts_dry_run_router.py` | 115 | Routes a committed registration into the TTS dry-run adapter (from docstring). |
| `src/agent_rocko/tts_cancel_router.py` | 108 | Routes a cancel to one exact, currently ready registration (from docstring). |
| `src/agent_rocko/tts_resource_admission.py` | 72 | Resolves the exact ready TTS registration then makes one resource reservation in the foundation resource authority. |
| `src/agent_rocko/tts_job_lifecycle.py` | 775 | Immutable handle for one exact TTS job instance with start, status advance, bounded wait, cancel and artifact fetch; each step re-resolves the pinned registration. |
| `src/agent_rocko/tts_job_lifecycle_checkpoint_store.py` | 652 | Bounded durable file store for one lifecycle handle (atomic write, previous copy, retire/restore with fsync). |
| `src/agent_rocko/tts_job_lifecycle_continuation.py` | 30 | One-shot continuation of a persisted lifecycle (status step). |
| `src/agent_rocko/tts_job_artifact_continuation.py` | 311 | Restartable continuation that waits for a persisted job and fetches its artifact without resubmitting. |
| `src/agent_rocko/tts_artifact_workflow.py` | 206 | Composes submit, bounded wait and artifact read into one typed workflow. |
| `src/agent_rocko/tts_artifact_delivery_commit.py` | 464 | Crash-safe, idempotent, no-clobber publication of one artifact and its receipt to caller-given paths, then retirement of the checkpoint. |
| `src/agent_rocko/tts_restart_dispatcher.py` | 216 | After a restart chooses between a first submission and continuing a persisted checkpoint; never resubmits an existing checkpoint. |
| `src/agent_rocko/tts_global_resource_lifecycle.py` | 452 | Ties an asynchronous TTS job lifecycle to global-resource leases (start, wait, cancel with release). |
| `src/agent_rocko/tts_operation_bridge.py` | 335 | Transport-neutral bridge between a TTS restart and the durable connection and operation authorities. |
| `src/agent_rocko/tts_operation_bridge_checkpoint_store.py` | 278 | Bounded decode-only durable checkpoints for the bridge. |
| `src/agent_rocko/tts_operation_bridge_execution.py` | 134 | Single-caller execution guard around the bridge. |
| `src/agent_rocko/tts_repository_result.py` | 137 | Records an accepted TTS bridge result as repository-work evidence in the repository vertical slice. |
| `src/agent_rocko/tts_repository_verification.py` | 139 | Records accepted TTS evidence into the verification authority. |
| `src/agent_rocko/tts_repository_review.py` | 122 | Records a verified TTS result into independent review authority. |
| `src/agent_rocko/tts_repository_completion.py` | 135 | Fail-closed completion of an approved TTS repository vertical slice. |

### Audio editor (AR-owned transfer)

| File | Lines | What it does |
|---|---|---|
| `src/tts_audio_core/__init__.py` | 24 | Re-exports the editor API (`apply_edits`, `render_to_file`, `extract_peaks`, `effect_capabilities`, `OPS`, `DONOR_SHA256`). |
| `src/tts_audio_core/audio_editor.py` | 722 | Non-destructive audio editing: an ordered list of edits (cut, trim, silence, fades, gain, pad, tempo, pitch, EQ, reverb, echo, compressor, de-reverb, de-ess, noise gate, loudness normalise) applied to a WAV; also peaks and effect capabilities. Imported by the main server's `media.audio` service (`media_audio_application_services.py:131`). |
| `src/tts_audio_core/audio_io.py` | 37 | Bounded audio decoding for references and the editor (`open_audio`, `read_audio`). |

### Folders beyond the skeleton

| Folder | Count | What it is |
|---|---|---|
| `engines/comfy/upstream/` | 818 files, 39.2 MB, 598 `.py` | A vendored, unmodified copy of ComfyUI 0.20.1 (commit `1ac60da2c9c8f83654204b2a1db13908cf7614f7`, GPL-3.0-only, `source_modified: false`) recorded with per-file hashes in `config/product/comfy-source-transfer.json`. Largest files are tokenizer data (9.1 MB, 6.7 MB, 3.4 MB). Sub-folders: `comfy` (275 files), `comfy_extras` (105), `comfy_api_nodes` (70), `blueprints` (68), `tests-unit` (62), `app` (34), `.github` (29), `custom_nodes` (2 example files) and others. AR does not import it: it runs `main.py` from this folder as a separate process (see Connections). |
| `engines/comfy/preserved/omni_bridge/` | 26 files, 199 KB | AR-owned adaptation of 24 Omni Studio ComfyUI nodes: 13 `.py` files plus 13 stray `.pyc` bytecode files. `__init__.py` registers `OmniChat`, `OmniDescribe`, `OmniTranscribe`, `OmniTTS` (call back into AR through `client.py` using `AR_COMFY_BRIDGE_URL` and a token file), plus multi-GPU routing nodes (`OmniRoute*`, `OmniMultiGPUWorkUnits`) and staged H3 / LTX video nodes. It sits outside the ComfyUI folder and is added to ComfyUI's custom-node search path only after `comfy_custom_node_payload.py` verifies it. |
| `engines/tts_server/` | 70 files, 1.65 MB (29 `.py`, 30 `.pyc`) | AR-owned adapted snapshot (not a live link) of the Linux donor TTS server `E:\tts_server\server`, imported 2026-08-27 (`ORIGIN.md`). `app.json` names it `agent-rocko-tts-engine` 0.1.0, visibility `private-loopback`. Listed file by file just below. |
| `engines/omni/` | 16 files, 0.61 MB | Not mapped here: the Omni (music/video) engine snapshot; belongs to the music/video mapper. |

How these folders relate to the image and to AR's own code:
- Neither engine is imported by the main server. `engines/comfy/upstream` is started as `python main.py` and spoken to over HTTP on loopback; AR only reads it as files (it parses `main.py` for its command-line flags in `comfy_start_options.validate_installed_flags`, and reads installed package metadata such as `comfyui-frontend-package` and `comfyui-workflow-templates` for templates and export). `engines/tts_server` is started as `python tts_api_server.py` (and one `tts_worker.py` per model), but unlike ComfyUI it imports AR modules in return (list under Connections), so it only runs where `agent_rocko` is importable: `runtime_supervisor.py:276-279` puts the checkout's `src/` on `PYTHONPATH` when the engine sits in the same checkout, otherwise the installed package is used (`runtime_limits.py:282`).
- The image supplies the Python libraries, not these folders: the ComfyUI and speech library sets are pinned in `packaging/linux/requirements/qualified-comfy-stack-cp314.lock`, `qualified-speech-transcription-cp314.lock` and `qualified-edge-speech-cp314.lock` (I read only the file names). Model weights are never in the repo: speech weights live under `<state>/models/tts`, ComfyUI weights are linked into `<state>/creator/comfyui/models`, and each speech engine's content is an optional component.
- Both folders are product source: `resolve_product_source_root()` (`product_source.py:29`) finds them at `/usr/local/share/agent-rocko/source/engines/...` (the default installed source root, `product_source.py:9`) or in a checkout. The self-build code lists `engines` among the source paths a build candidate carries and qualifies (`production_self_build.py:177`, `self_build_static_qualification.py:39`). Whether the base image build also copies `engines/` I did not verify.
- An installed optional component `omni.comfyui` can replace both the ComfyUI source and its interpreter for a given instance (`optional_comfy_runtime.py:20-37`); without it ComfyUI must run on the image's own Python.

`engines/tts_server/server/` (line counts are real lines):

| File | Lines | What it does |
|---|---|---|
| `tts_api_server.py` | 7247 | The gateway: a FastAPI app on `127.0.0.1:<AR_TTS_INTERNAL_PORT>` (default 18190), every `/api/` call needs a token (`require_api_token` `:527`). Jobs, workers, models, voices, projects, transcription, audio editing, maintenance. `_run_pipeline` `:3418`, `_process_single_chunk` `:2975`, `_verify_whisper_via_worker` `:3996`, `transcribe_upload` `:5345`. Also serves its own old web page at `/` (`:7174`). |
| `tts_worker.py` | 2835 | One process per loaded model (its own FastAPI on `127.0.0.1:<worker port>`): `/load`, `/unload`, `/infer` (`:2585`), `/transcribe` (`:2732`), `/health`. Holds the built-in `_infer_<engine>` functions for 19 older engines (`_infer_dispatch` `:990`) and loads adapters for the rest. |
| `worker_manager.py` | 1045 | Spawns, health-checks, scales and kills worker processes (`subprocess.Popen` `:268` of `tts_worker.py`), detects GPUs, plans placement with AR's `tts_placement`, reclaims file cache. |
| `worker_registry.py` | 289 | Thread-safe table of workers, their status and port, and load balancing. |
| `job_manager.py` | 1159 | Durable job records (JSON per job folder), progress, per-chunk results, cancel, recovery of stale jobs, 72 hour clean-up, orphan folders. |
| `audio_processing.py` | 332 | `post_process` (`:203`): seven-stage cleanup (de-reverb, 80 Hz high-pass, de-esser, tempo change, silence trimming, loudness normalisation, peak limit); a stage whose library is missing is skipped. |
| `audio_assembler.py` | 199 | `assemble_chunks` (`:16`) joins chunk WAVs with pauses/crossfade and padding; `convert_format` (`:159`) writes mp3/ogg/m4a/flac through the `ffmpeg` program (wav is a copy). |
| `audio_editor.py` | 625 | The engine's own copy of the non-destructive audio editor behind `/api/audio/*` (a second copy of `src/tts_audio_core/audio_editor.py`). |
| `audio_io.py`, `audio_profiles.py`, `text_utils.py`, `pathsafe.py`, `sidecar_paths.py` | 33, 14, 48, 23, 46 | Small helpers: bounded audio decode; shims re-exporting AR's `tts_static_planning` profiles and text chunking so engine and public planning cannot drift; path containment check; sidecar file naming. |
| `config.py` | 430 | AR-owned configuration: every path root comes from `AR_STATE_ROOT`, `AR_CACHE_ROOT`, `AR_RUN_ROOT`, `AR_LOG_ROOT`; port ranges; `MAX_RETRIES = 3`, `MAX_JOB_AGE_HOURS = 72`, Whisper default tolerance 80. |
| `model_content.py` | 467 | Fail-closed gate: a model may load only when its optional component is installed and its owned files are present (`require_observed_runtime_content`). |
| `reference_artifacts.py`, `reference_audio.py` | 804, 180 | Job-owned staging of ordered reference artifacts for VibeVoice and bounded preparation of reference audio. |
| `transcription_receipts.py` | 448 | Bounded receipt store for uploaded-audio transcriptions (the retained-result protocol). |
| `discovery.py` | 436 | Publishes a JSON description of the gateway (endpoints, auth, PID) into an app-owned run folder (`DISCOVERY_DIR`) at gateway start and lists peers for `/api/peers`; the donor's cross-app discovery. |
| `speech_adapters/` | 10 `.py` (151, 103, 98, 71, 44, 214, 61, 107, 119, 198) | `__init__.py` is the adapter interface (`load`, `infer`, `teardown`, `AdapterContext`, part placement from `TTS_WORKER_PLACEMENT`). One module each for `audex`, `breeze`, `chatterbox_multilingual`, `chatterbox_turbo`, `drama`, `lux`, `qwen3_tts`, `tada`, and `underdog` (a recognizer). |
| `static/` | 9 files, 169 KB | The old stand-alone web page (`index.html`, `app.js`, `style.css`, `tab-*.js`). |
| `__pycache__/` | 21 + 9 `.pyc` | Stray bytecode (cp313) beside the sources. |

## Connections

Called by:
- `cli.py` builds and wires everything (see "How it works"). `served_ui.py` reads the gateway state for `/health` (`served_ui.py:2822`).
- The model/tool surface: `mediated_application_services.py`, `task_execution_authorization.py`, `harness_routing.py` and `mediated_tool_builtin.py` name `comfy.*` and `tts.*` capabilities; `job_tool_server.py` and `cli_job_fabric.py` give CLI job workers an `image_generate` tool that compiles, submits, waits and reads the image bytes through the same `comfy.*` bindings, and start a ComfyUI instance on demand (`cli_job_fabric.py:3014-3050`); `workspace_task_tools.py` / `workspace_experiment_application_services.py` expose `application.workspaces.image_generate`.
- `vme_speech_runtime.py`, `vme_transcription.py`, `creator_production.py` call `tts.synthesize`, `tts.transcribe` and `tts.manage`; `media_audio_application_services.py` imports `tts_audio_core`.
- `creative_resource_monitor.py` periodically reconciles Comfy and TTS resource leases (it imports `comfy_workflow_runtime` and `tts_private_api`).
- `workflow_completion_delivery.py:189` and `render_completion_delivery.py:43` use `comfy_completion_delivery`.
- `browser_control.py:1983` calls `comfy_template_export.export_on_browser_driver`; `api_contracts.py:1119` uses `comfy_start_options.startup_options_schema`.
- The browser UI (`src/agent_rocko/ui/`): `comfy-*.js` (9 files), `tts-*.js` (4), `asr-*.js` (2) and `vme-speech-panel.js` call these capabilities.
- The engine processes import AR modules from this area: the gateway imports `tts_engine_registry`, `tts_placement`, `tts_precision`, `tts_diagnostics`, `speech_postprocessing`, `speech_verification`, `speech_effect_wait`, `tts_static_planning`, `process_identity`; workers import `speech_worker_resources`, `speech_effect_wait`, `speech_precision`, `asr_choices`, `speech_verification`, `tts_placement`, `runtime_limits`; the worker manager imports `speech_worker_resources`, `tts_placement`, `gpu_inventory`, `bounded_subprocess_output`.
- Only `legacy_api.py` and tests import the shared-ingress TTS chain.

Calls (the main ones, from the skeleton `uses:` lines and my reading):
- Application service registry and context (`application_services`), durable stores (`job_document_store`), product artifact store (`product_artifacts`), product operation identity and projection (`product_operation_contracts`, `product_operation_identity`, `job_document_operation_projection`).
- Resources: `creative_resource_leases`, `global_resource_broker`, `global_resource_contracts`, `resource_contracts`, `private_worker_lifecycle` (called "H1" in code comments: process lifecycle truth), `distro_containment`, `gpu_inventory`, `runtime_limits`, `process_identity`.
- Process start: `group_launch.base_interpreter` (the image's own Python), `python_environment_use.launch_argv`, `bounded_subprocess_output`, `product_source.resolve_product_source_root`.
- Components and downloads: `optional_components`, `component_packs`, `component_transaction`, `native_component_usage`, `native_installed_authority`, `qualified_native_component`, `shared_dependency_graph`, `model_hub`, `model_hub_download_worker`, `model_http_control`.
- Chat and events: `orchestrator_fabric`, `harness_event_store`, `render_completion_delivery`, `workflow_delivery_origin`, `remote_ingress`, `omni_generic_generation` (bridge).
- Foundation seam used only by the unwired chain: `contract_spine`, `adapters`, `shared_ingress`, `internal_listener_authority`, `capability_directory`, `resource_authority`, `connection_authority`, `operation_authority`, `repository_vertical_slice`, `receipt_authority`, `verification_authority`, `review_authority`.

Runs as:
- Main server process in the distro: all `*_application_services`, `ComfyWorkflowRuntime`, `ComfyWorkflowCatalog`, supervisors, `TtsPrivateApiClient`, transcription operations, completion delivery.
- Separate processes, all started from the distro (nothing in this area runs on Windows): ComfyUI (`python <source>/main.py`, new session, registered with `DistroProcessContainment`, loopback port 18388-18399); the TTS gateway (`python engines/tts_server/server/tts_api_server.py --host 127.0.0.1 --port 18190`, `runtime_supervisor.py:524-545`); one TTS worker per loaded model (ports 19100-19999 by default); the extension acquisition worker (`python -m agent_rocko.comfy_extension_worker`, short-lived).
- Modules from this area (`tts_engine_registry`, `tts_placement`, `speech_*`) are loaded in three kinds of process: the main server, the gateway, and each worker.
- ComfyUI refuses to run in a venv and, without an installed `omni.comfyui` component, must use the image's own Python (`comfy_private_supervisor.py:460-469`).

Where this area hands over:
- Resource management (the global resource broker, creative leases, private worker lifecycle, host pressure): other mapper. This area only asks for admission and reports back.
- Music and video: `engines/omni`, the Omni generation service that the Comfy bridge forwards to (`omni_generic_generation`), and the video/media modules that consume speech and transcription (`vme_*`, `media_audio_application_services`).
- Component installs: the optional components `omni.comfyui`, `tts.core`, `tts.<engine>`, `tts.whisper*`, `tts.underdog`, `tts.audiocpp` (all in `config/product/optional-components.json`), component packs, model downloads (`model_hub*`), and the packaging files. This area only checks "is the content installed" (`model_content.py` in the engine, `speech_native_runtime.py`) and links downloaded models into ComfyUI (`comfy_model_bindings.py`).
- The model/tool layer that turns a chat or job request into a call of these services (mediated tools, Full auto checks) and the browser UI pages.
- `runtime_supervisor.py` (process owner of the TTS gateway, also owns the MiniMax music worker) is not in this share; I read only its TTS part.

## A picture, end to end

How a request reaches this area: a chat model or CLI job calls the `comfy.workflows` / `comfy.manage` tools (through the mediated tool layer or `job_tool_server.py`, both outside this share). From there:

1. Is ComfyUI running? `comfy.manage` action `instances` (`comfy_application_services.py:439`) lists ready instances (`PrivateWorkerComfyInstanceProvider.instances`, `comfy_workflow_runtime.py:799`). If none, a start is needed:
   - `comfy.manage` action `start` (`comfy_application_services.py:498`) with `{instance_id, port}` and `dry_run: false` (the default is a plan only, `:535`). With no GPU named, `comfy_gpu_choices`/`choose_comfy_gpu` (`comfy_private_supervisor.py:322`, `:353`) take the card with the most room (needs at least 2048 MB, leaves 1024 MB free).
   - `ComfySupervisorDirectory.start` (`:1699`) refuses while an extension change is pending, saves the launch configuration, builds `ComfyPrivateSupervisor` (`_new_supervisor` `:1566`) and calls `start` (`:777`): `lifecycle.reserve` (`:794`), `_admit_resources` (`:802`, `:679`: asks the broker for CPU, RAM (default 4096 MB), VRAM per card, and 64/32 MiB/s I/O), port check, optional bridge credential (`:806`), `subprocess.Popen` of `python main.py --listen 127.0.0.1 --port N --base-directory ... --disable-api-nodes --disable-manager-ui` (`:815`, argv `:596`), `containment.register` (`:836`), `_bind_resources`, wait up to 600 s for `/system_stats` (`:873`), `mark_ready` (`:880`) and a heartbeat thread.
2. Models bound: a graph names model files. `comfy.workflows` action `requirements` (`:647`) lists them and any same-named downloads or bindings (`comfy_requirements.py:5`). The model hub downloads the file (outside this area); `comfy.manage` action `model_bind` (`:431`) with `dry_run: false` hard-links it to `state/creator/comfyui/models/<category>/ar-hub/<digest>/<file>` and writes a receipt (`comfy_model_bindings.py:160`). `_prepare_roots` writes `ar-source-paths.json` so ComfyUI finds those folders (`comfy_private_supervisor.py:500-549`); a model volume may be added (`additional_model_roots`).
3. Workflow chosen or compiled, one of:
   - a readable `plan` -> `runtime.compile` (`comfy_workflow_runtime.py:2335`) -> `compile_comfy_symbolic_plan` against the instance's `/object_info`; `submit` with `plan` compiles at `comfy_application_services.py:933` and remembers a fingerprint so a replay does not recompile (`symbolic_replay`, `:2366`);
   - a full API graph passed as `workflow`;
   - a saved workflow: `catalog_materialize` (`:749`) -> `materialize_comfy_catalog_workflow` (`comfy_workflow_parameters.py`), then submit the result;
   - an installed template: `template_get` with `export_api` (`:622-646`) -> `compile_installed_template` (`comfy_template_export.py:353`).
4. Submit: `comfy_application_services.py:897-963` -> `runtime.submit` (`comfy_workflow_runtime.py:2388`). In `_submit_fenced` (`:2435`): replay/idempotency check (`:2450-2469`), input media qualified (`_qualify_input_media`, `:2482`), exact instance resolved (`:2494`), input loader nodes rewritten (`_bind_input_workflow`, `:2506`), save nodes renamed to `ar-output-<hash>/<node>` (`bind_output_names`, `:2512`), optional placement (`:2520-2526`), live validation (`:2527`), resource lease (`_admit_resource_lease`, `:2532`, `:1643`), durable document created (`:2601`), input files staged into ComfyUI's input folder (`stage_input`, `:2675`), model-load claim (`_claim_workflow_load`, `:2701`), then `client.submit` posts `/prompt` (`:2711`); the saved state becomes `running` with the `prompt_id` (`:2735-2750`). If the reply is lost the state is `indeterminate`, never silently retried (`:2728`).
5. The job runs inside ComfyUI. Callers use `wait` (`comfy_application_services.py:971`), `status` (`:1003`, refreshes by default), `preview` (`:997`, `comfy_preview.observe_preview`), `events` (`:1070`), or `cancel` (`:1015`, `comfy_workflow_runtime.py:3495`). `_refresh_fenced` (`:2899`) reads history, queue and job progress and decides running, completed, failed or cancelled.
6. Output owned and delivered: on success `_complete` (`:3016`): list outputs (`client.output_descriptors` `:3027`, at most 256), stream each into a temporary file under the artifact store's temp folder (`stream_output` `:3061`), verify size, PNG header/trailer and embedded identity (`:3076-3091`), then `artifact_store.ensure_file` (`:3104`, producer `comfyui`, parent artifacts = the input artifacts, provenance with prompt id and workflow hash) and a pin (`comfy.output`, `:3146`). The final receipt (`:3239`) records `technical_validation: media_signature_verified` and `perceptual_review: not_run`. The completed document is saved (`:3296`) and `_persist_terminal_cleanup` (`:3320`, defined `:1798`) deletes ComfyUI's private copies of owned outputs and staged inputs (`cleanup_outputs` `comfy_private_supervisor.py:1515`, `cleanup_inputs` `:1462`) and releases the leases.
7. Delivery to the asker:
   - Chat: if the submit came from a chat capsule, its origin was recorded at submit (`chat_delivery_origin`, `comfy_application_services.py:959`); `ComfyCompletionDelivery.track` (`:105`) and the delivery scan (`scan_page` `:206`, `_deliver` `:146`) refresh the job and append a `MEDIA_EVENT` notice (`:195`) holding only ids and hashes, flagged `instruction_authority: false`. The UI shows the image from the artifact store (outside this area).
   - CLI job: `job_tool_server.py` (`ComfyJobImages.result`, line 184) reads `final_receipt.artifact_ids[0]` and fetches the bytes through `artifacts.content` in ranges, checks size (at most 8 MiB) and hash, and writes them into the job's project copy.
8. Stopping: `comfy.manage` action `stop` (`:554`) / `stop_all` (`:563`, needs confirmation `stop-all-comfy`) -> `ComfyPrivateSupervisor._stop_owned` (`:1009`), which releases the broker lease only after the process group is gone.

## A voice clip, end to end

Synthesis (`tts.synthesize`):

1. Gateway must be ready. `client()` (`tts_application_services.py:833`) refuses with `tts.runtime_unavailable` and the next step `tts.manage connect` when `runtime.status().ready` is false. `submit` does not start the gateway by itself; `connect` (`:1653`) and `load` (`:1903`, with `before_effect=prepare_model_load`, `:1405`) do, via `runtime.start` -> `AgentRockoRuntimeSupervisor._start_locked` (`runtime_supervisor.py:480`: reserve worker record, port check, `Popen` of `tts_api_server.py` at `:536`, wait for `/health` and the `api_token` file, mark ready).
2. A model should be loaded or loadable. `tts.manage` action `load` (default `dry_run: true`, `:1927`) shows `review_tts_capacity` (`:1952`); with `dry_run: false` it POSTs `/api/models/<model>/load` (`:1977`). Inside the gateway `WorkerManager.spawn_worker` (`worker_manager.py:78`, `_spawn_worker_unlocked` `:152`) plans placement (`tts_placement.plan_speech_load`), launches `tts_worker.py` (`Popen` `:268`) with `SpeechWorkerLaunch` booking its base resources, then loads the model (`/load`, `:398`).
3. Request checked: `synthesis()` (`:2286`) -> `_model` (`:249`), `model_request` (`:1383`, forbids paths and raw reference audio, text up to 100,000 characters), `validate_tts_voice_identifier`, `plan_tts_synthesis` (`tts_static_planning.py:975`: chunks via `chunk_text_for_model` `:825`, effective parameters and audio profile, recognizer language rules). `dry_run` returns the plan and stops (`:2367`).
4. Durable reservation and resources: `guarded_effect` (`:1362`) -> `_guarded_effect` (`:1171`): `authority.reserve` (`:1185`, idempotency key, state `reserved`), cancellation check (`:1217`), `admit_tts_resources` (`:1249`, a 1000 millicore finishing lane per job), then the effect `POST /api/tts/<model>/submit` (`:2387-2403`). An ambiguous failure marks the operation `indeterminate`; a definite refusal releases the lease and marks it `rejected` (`:1296-1316`); success stores the gateway's `job_id` (`:1317-1353`).
5. Gateway: `tts_model_submit` (`tts_api_server.py:2399`) -> `_handle_pipeline_request` (`:2774`) -> `_prepare_pipeline_request` (`:2655`: re-chunks with the same AR function, resolves output folder, profile) -> job created in `JobManager` and `_run_pipeline` started in a thread (`:3418`): `require_observed_runtime_content` (component installed?), `_ensure_pipeline_worker_ready_sync` (`:3373`), then chunk by chunk `_process_single_chunk` (`:2975`) either sequentially or in parallel over several workers (`_run_chunks_sequential` `:3100`, `_run_chunks_parallel` `:3140`; Bark is always sequential).
6. Per chunk: `_infer_via_worker` (`:3818`) POSTs `/infer` to the worker (`tts_worker.py:2585`), which runs the engine's adapter (`speech_adapters.get_adapter`) or its built-in `_infer_<engine>` (`:990`); resource refusals are retried only through `post_with_resource_wait` (30 s). The raw audio gets front padding, then `post_process` (`audio_processing.py:203`) inside `speech_postprocessing_scope` (one CPU lane). If `verify_whisper` is on, `_verify_generated_chunk` (`:2954`) -> `_verify_whisper_via_worker` (`:3996`) transcribes the chunk in the Whisper worker and `transcript_similarity` must reach the tolerance (default 80); a failed chunk is retried up to `auto_retry` (default 3) times.
7. Assembly: chunk WAVs are joined by `assemble_chunks` (`audio_assembler.py:16`), converted by `convert_format` (`:159`) to the requested format, subtitles are optionally made (`_generate_srt_in_pipeline`), and the job is marked completed. The audio stays in the gateway's job folder under `<state>/artifacts/tts/` until the main server imports it.
8. Status and collection: `status` (`tts_application_services.py:2670`) polls `GET /api/jobs/<id>`, then `reconcile_tts_resources` (`:798`) maps the worker bindings onto the resource lease; `stream` (`:2995`) streams snapshots. `output_import` (`:2802`) -> `import_private_artifact` (`:1075`): download to a temporary file, signature check (`_media_signature` `:345`), `artifact_store.put_file` (`:1109`, producer `agent-rocko.tts`, id `sha256:<hash>`), append to the operation (`authority.append_artifact`, `:2848`), then `POST /api/jobs/<id>/output/acknowledge` so the gateway can release its copy (`:2856`). `srt_import` and `timing_import` do the same for captions.
9. Cancel: `cancel` (`:2691`) POSTs `/api/tts/<model>/cancel`; `rerun_chunk` and `edit_chunk` (`:2715`) change one chunk of an existing job.

Transcription (`tts.transcribe`):

1. `transcription()` (`tts_application_services.py:2920`): only action `transcribe` (or `recover_result`); the input must be an existing audio artifact (video is refused with a hint to use `media.finish extract_audio`), at most 50 MiB (`:2960`); `whisper_size` must be one of the seven recognizer choices; settings plus an `semantic_sha256` identity are built (`:2980-2986`).
2. `TranscriptionOperations.transcribe` (`tts_transcription_operations.py:295`): reserve a durable operation, ask the gateway for the retained-result protocol (`GET /api/transcribe/attempts/protocol`, `tts_api_server.py:5259`), bind a submission id to the gateway generation (`_bind`, `:102`), then stream the artifact bytes to `POST /api/transcribe/upload` (`:5345`, retained variant `_retained_transcription_upload` `:5315`).
3. Gateway: `_ensure_whisper_worker_ready` (`:6488`) starts or finds the Whisper worker, marks it busy, and `_asr_infer` (`:5205`) POSTs the audio to the worker's `/transcribe` (`tts_worker.py:2732` -> `transcribe` `:2438`). The worker loads the requested size (`_get_whisper_model`, at most two sizes kept, least recently used evicted, `:2418`) or, for `underdog`, the adapter's `ASR` backend (`speech_adapters/underdog.py`), and returns the recognizer's result (text and, when asked for, word timings).
4. Back in the main server `_persist` (`tts_transcription_operations.py:209`) saves the result as a JSON artifact (`application/json`, producer `agent-rocko.tts.transcription`, parent = the audio artifact, `:219`), settles the operation and acknowledges the gateway's retained copy (`_acknowledge` `:278`). `recover_result` (`:405`) fetches the retained result after a crash without uploading or running again.

## The TTS engines

All 34 entries of `TTS_ENGINES` in `src/agent_rocko/tts_engine_registry.py` (start line in the second column). "Run" says where the code that loads and runs the engine lives, inside the worker process `engines/tts_server/server/tts_worker.py`: "built-in" means a `_infer_<id>` function in that file (list at `:990`); "adapter X" means `engines/tts_server/server/speech_adapters/X.py`. `VRAM` is the registry's planning estimate in GB (`vram_gb`), checked again at load. Each engine's weights and code come from an optional component `tts.<id>` (names in `config/product/optional-components.json`; component-pack specs exist under `packaging/linux/component-pack-specs/` for the 14 adapter engines).

| Engine id | Line | Shown as | Kind | VRAM | Run | Notes |
|---|---|---|---|---|---|---|
| `bark` | 59 | Bark | synthesis | 6 | built-in `_infer_bark` `:1253` | Laughter, music, emotions; always chunk-sequential (history chaining); bundled v2 voice presets |
| `chatterbox` | 105 | Chatterbox | synthesis | 4 | built-in `:1337` | Emotion control, reference-audio cloning |
| `dia` | 149 | Dia 1.6B | synthesis | 8 | built-in `:1431` | `[S1]`/`[S2]` dialogue tags |
| `f5` | 191 | F5-TTS | synthesis | 3 | built-in `:1381` | Diffusion TTS; needs reference audio and its transcript |
| `fish` | 230 | Fish Speech | synthesis | 5 | built-in `:1154` | OpenAudio S1-mini, cloning |
| `higgs` | 277 | Higgs Audio 3B | synthesis | 16 | built-in `:1718` | Registry says CPU supported |
| `kokoro` | 341 | Kokoro 82M | synthesis | 1 | built-in `:1220` | Light, 54 built-in voices |
| `qwen` | 384 | Qwen Omni 7B | synthesis | 16 | built-in `:1504` | Two-voice speech output |
| `vibevoice` | 433 | VibeVoice | synthesis | 7 | built-in `:1568` | Long-form, up to four voices; ordered reference artifacts via `/api/tts/vibevoice/artifacts/submit` |
| `whisper` | 483 | Whisper | transcription | 10 (base worker 1.0) | `tts_worker.py` `transcribe` `:2438`, `speech_precision.load_local_whisper` | Sizes tiny/base/small/medium/large/turbo, each its own component `tts.whisper*`; used for verification, subtitles and `tts.transcribe` |
| `underdog` | 500 | Underdog ASR | transcription | 3 | adapter `underdog` (recognizer `ASR`), hosted by the Whisper worker | English only, Parakeet-TDT 0.6B, removes fillers, word timings; `asr_backend: True` |
| `xtts` | 532 | XTTS v2 | synthesis | 3 | built-in `:1059` | 17 languages, 58 built-in voices, cloning |
| `qwen3tts_base` | 636 | Qwen3-TTS 1.7B Base | synthesis | 6 | adapter `qwen3_tts` (mode `base`) | Voice cloning from a clip, family `qwen3_tts` |
| `qwen3tts_base_small` | 713 | Qwen3-TTS 0.6B Base | synthesis | 4 | adapter `qwen3_tts` | Same, 0.6B |
| `qwen3tts_custom` | 790 | Qwen3-TTS 1.7B CustomVoice | synthesis | 6 | adapter `qwen3_tts` | Nine built-in voices, style instructions |
| `qwen3tts_custom_small` | 878 | Qwen3-TTS 0.6B CustomVoice | synthesis | 4 | adapter `qwen3_tts` | Style instructions need the 1.7B variant |
| `qwen3tts_design` | 962 | Qwen3-TTS 1.7B VoiceDesign | synthesis | 6 | adapter `qwen3_tts` | Voice designed from a text description |
| `speecht5` | 1042 | SpeechT5 | synthesis | 1 | built-in `:1790` | Multi-speaker, light |
| `parler` | 1091 | Parler-TTS | synthesis | 2 | built-in `:1823` | Voice described in text |
| `outetts` | 1159 | OuteTTS 1.0 0.6B | synthesis | 3 | built-in `:1862` | 14 languages, reusable cloning profiles |
| `vits` | 1201 | VITS | synthesis | 0 | built-in `:1946` | Single speaker, no GPU needed |
| `edge` | 1240 | Edge TTS | synthesis | 0 | built-in `:1955` | Network-backed (Microsoft cloud voices, no weights); `network_backed: True` |
| `voxtral` | 1303 | Voxtral 4B TTS | synthesis | 20 | built-in `:2268` | 9 languages, 20 preset voices; staged memory use (`voxtral_stage_memory_utilizations`) |
| `voxcpm2` | 1374 | VoxCPM2 | synthesis | 8 | built-in `:2212` | 30 languages, 48 kHz, cloning and voice design |
| `breeze` | 1414 | Breeze TTS 2 | synthesis | 9 | adapter `breeze` | Parts: model 8 + codec 1 (CPU ok); `requires_gpu`, min compute capability 8.0 |
| `chatterbox_mtl` | 1470 | Chatterbox Multilingual | synthesis | 5 | adapter `chatterbox_multilingual` | 23 languages |
| `chatterbox_turbo` | 1538 | Chatterbox Turbo | synthesis | 4 | adapter `chatterbox_turbo` | Fast English, inline `[laugh]` tags |
| `csm` | 1586 | Sesame CSM-1B | synthesis | 5 | built-in `:2016` | Conversational |
| `orpheus` | 1634 | Orpheus 3B | synthesis | 8 | built-in `:2107` | 8 preset voices, inline emotion tags |
| `lux` | 1686 | LuxTTS | synthesis | 1.25 | adapter `lux` | Parts model + vocoder both CPU ok; `cpu_fallback` (can run on CPU) |
| `tada` | 1712 | TADA 1B | synthesis | 8.2 | adapter `tada` | Defined in a loop with `tada3b`; parts model/encoder/decoder; `requires_gpu`, capability 8.0 |
| `tada3b` | 1712 | TADA 3B Multilingual | synthesis | 13.4 | adapter `tada` | 10 languages; only one language aligner in memory |
| `audex` | 1761 | Audex 2B | synthesis | 8.6 | adapter `audex` | Parts model 5.4 + decoder 3.2 (CPU ok); `requires_gpu`, capability 8.0; no transcription |
| `drama3` | 1790 | Drama-3 Q2_K | synthesis | 8 | adapter `drama` | `cpu_offload` (about 16 GiB system RAM), `requires_gpu`; needs the native library of component `tts.audiocpp` (`speech_native_runtime.py`) |

Count check: 19 built-in synthesis engines, 13 adapter synthesis engines, plus 2 recognizers = 34. The registry docstring (`tts_engine_registry.py:25`) says new engines must ship as adapters and legacy ones use the worker's built-in dispatch, which matches `tts_worker.py:990`.

## Where its data lives at run time

Roots come from environment variables with these defaults: `AR_STATE_ROOT=/var/lib/agent-rocko`, `AR_CACHE_ROOT=/var/cache/agent-rocko`, `AR_RUN_ROOT=/run/agent-rocko`, `AR_LOG_ROOT=/var/log/agent-rocko` (`runtime_supervisor.py:213-216`, `engines/tts_server/server/config.py:27-30`). Everything is inside the distro.

Pictures (ComfyUI):
- `<state>/creator/comfyui/` (`comfy_private_supervisor.py:1204`): `configurations/<worker>.json` saved launch settings; `<instance_id>/output`, `input`, `user/comfyui.db`, `ar-source-paths.json`, `bridge-credential-<generation>.json` (owner-only token file); `models/` (hard-linked model bindings, large, user-chosen); `custom_nodes/` (installed extensions, user data); `model-bindings/<id>.json` receipts; `runtime-bindings/<instance>.json`; `extension_preparations/`; `extension_publications/{transactions,installed,pending.json}`.
- `<state>/jobs/comfy-operations.sqlite3` and `comfy-workflow-catalog.sqlite3` (`cli.py:1898`, `:1910`): job history and saved workflows. User-visible history; under the project's test-mode rule these are AR-made data.
- Finished pictures: the product artifact store (content-addressed; its path belongs to the artifacts mapper). Operation-owned private copies in `<instance>/output` and `input` are deleted after completion (`cleanup_outputs`, `cleanup_inputs`).
- Cache (disposable): `<cache>/comfyui/<instance>/temp` and `<cache>/comfyui/{torch,xdg,triton,cuda,numba,matplotlib}` (`comfy_private_supervisor.py:577-582`); `HF_HOME` points at `<state>/creator/comfyui/models`.
- Logs: `<log>/engines/comfyui/<instance>.log`.

Speech (TTS gateway and workers):
- `<state>/jobs/tts-application-operations.sqlite3` (`cli.py:2705`): durable operation records for `tts.*`.
- `<state>/artifacts/tts/` (`OUTPUT_DIR`) with `jobs/<job>/` holding chunk WAVs, final audio, subtitle files and `job.json`; the gateway removes old jobs after 72 hours (`MAX_JOB_AGE_HOURS`). Disposable once imported as artifacts.
- `<state>/content/tts/voices/` (`VOICE_DIR`): reference voices people uploaded. User data.
- `<state>/models/tts/` (`MODELS_DIR`, overridable with `TTS_SERVER_MODELS_DIR`) and `<state>/component-pack-views/components`: model weights and pack views. Large; not disposable.
- `<state>/managed/tts/optional-code`, `<state>/managed/tts/source`: managed engine code. A `<state>/secrets/tts` folder exists in config (`config.py:56`); I did not read it.
- `<cache>/tts/{home,xdg-*,tmp,pip,numba,triton,cuda,torchinductor,matplotlib}`: disposable; `speech_cache.py` reviews and clears the six cache categories listed there.
- `<run>/engines/tts/api_token` and `supervisor-process.json` (`runtime_supervisor.py:164-165`), discovery file under `<run>/internal-registry/tts`: runtime only.
- `<log>/engines/tts/engine.log` (bounded) and `<log>/engines/tts/workers/worker_*.log` (pruned to 50 families).
- Recognized text and finished speech reach the rest of AR as artifacts in the product artifact store.

## Settings and switches

- `AR_ENABLE_EMBEDDED_ENGINES` (`cli.py:254`, used `:2150`): when true the TTS gateway starts at server boot; otherwise it starts on `tts.manage connect` or `load`.
- `AR_TTS_INTERNAL_PORT` (default 18190; `runtime_supervisor.py:199`, `config.py:245`), `AR_TTS_WORKER_PORT_MIN` / `AR_TTS_WORKER_PORT_MAX` (19100 / 19999; `config.py:272-273`), `AR_PORT` (public port 10190, never usable as an engine port).
- `TTS_SERVER_GPU_RESERVE_GB` (default 1.5; `tts_capacity_preflight.py:40`), `TTS_SERVER_MODELS_DIR` (`config.py:40`), `AR_DISTRO_NAME` (`config.py:23`).
- `TTS_WORKER_PLACEMENT` (JSON part-to-device map set by the worker manager; `speech_adapters/__init__.py:32`); `AR_SPEECH_RESOURCE_RECEIPT`, `AR_SPEECH_PARENT_IDENTITY`, `AR_SPEECH_GPU_KEYS` (set by the parent for each worker; `speech_worker_resources.py:33-35`).
- Whether the global resource broker is on (`harness_bootstrap.global_resource_broker_enabled`, called at `speech_worker_resources.py:52`): when off, speech runs in an explicit standalone mode with no booking.
- `AR_COMFY_SOURCE_ROOT` (override of the ComfyUI folder; `comfy_private_supervisor.py:1199`; an override disables the preserved Omni nodes, `comfy_custom_node_payload.py:265`), `AR_SOURCE_ROOT` / `AR_INSTALLED_SOURCE` (`product_source.py:32`), `AR_COMPONENT_ROOT` (`speech_native_runtime.py:38`), `TORCH_DEVICE_BACKEND_AUTOLOAD` (default off for ComfyUI, `comfy_private_supervisor.py:566`).
- Per-start ComfyUI options (`ComfyLaunchConfiguration`, `comfy_private_supervisor.py:180`): `vram_mode` (normal, highvram, lowvram, novram, cpu), `precision`, `preview_method`, `disable_pinned_memory`, `cpu_memory_mb` (default 4096), `gpu_uuids` + `vram_budget_mb_by_gpu`, and up to 32 keys in `startup_options` (catalog in `comfy_start_options.py`). A start defaults to `dry_run: true`.
- Speech per-request choices: output format (wav, flac, m4a, mp3, ogg), `verify_whisper`, `whisper_model`, `generate_srt`, `srt_size`, `skip_post_process`, `tolerance`, `auto_retry`, `precision` and `placement` on a model load, `device`.
- Full auto and other approval stops are decided in the tool layer outside this share (for example the Full auto check on `comfy.workflows` submit and `comfy.manage` start in `job_tool_server.py` and `cli_job_fabric.py:3021`).

## Tests

- `tests/foundation/`: 187 files whose names match comfy, tts, speech or asr: 74 `test_comfy*`, 72 `test_tts*` (names cover application services, registry, placement, precision, static planning, the lifecycle chain, repository seams, transcription receipts and recovery, worker controls and stop proofs), 19 `test_speech*`, 2 `test_asr*`, 6 `test_shared_ingress_tts*`, and 14 others (for example `test_optional_comfy_runtime`, `test_imgfix2_worker_comfy_start`, `test_creative_comfy_examples`, `test_outetts_worker_controls`, `test_vme_speech_*`).
- `tests/adapters/`: 7 `test_tts_*_adapter.py` files for the typed adapters used by the shared-ingress chain.
- `tests/` (top level): `test_tts_adapter.py`, `test_tts_cancel_router.py`, `test_tts_dry_run_router.py`.
- `tests/ui/`: 17 node test files (`comfy-*.test.mjs` x13, `speech-lazy-runtime`, `tts-client`, `tts-voice-batch`, `vme-speech-panel`) plus 2 fixtures.
- `src/agent_rocko/self_build_tests/`: 34 files in all; `test_workspace_image_generate.py` covers the workspace picture tool and `test_full_auto_own_reads_pin.py` mentions Comfy.
- I did not read any test. I did not check for tests of the engine folders themselves (`engines/...`).

## Things that looked off

1. Large chain that production does not reach (confirmed by import search of `src/agent_rocko`): the 21 files listed under "the shared-ingress job lifecycle chain" (about 5,275 lines) are imported only by each other and by `legacy_api.py` (whose docstring at `legacy_api.py:1` calls it a "minimal import surface", and `__init__.py:5` says it is for migration and qualification). `cli.py` has no reference to `shared_ingress`, `tts_route` or the lifecycle modules, and `SharedIngressGateway` is imported only by this chain. The live speech path is `tts_application_services.py` -> `tts_private_api.py`. I did not search `tools/`, `config/` or `packaging/` for other users (the search guard blocks it). Worth a decision: keep as a qualification seam or retire.
2. `tts_dependency_locks.py` (601 lines) has no importer in `src/agent_rocko` except tests (confirmed for `src/agent_rocko` and top-level `tools/*.py`; sub-folders not searched). It reads `config/product/tts-engine-lock-status.json`. Suspected unused at run time.
3. Two copies of the audio editor (confirmed): `src/tts_audio_core/audio_editor.py` (722 lines, carries `DONOR_SHA256` at `:55`, used by the main server's `media.audio` service) and `engines/tts_server/server/audio_editor.py` (625 lines, used by the gateway's `/api/audio/*` routes). They differ in size and imports; whether behaviour has drifted I did not check. `audio_io.py` is duplicated the same way (37 vs 33 lines).
4. The gateway still serves its own old web page (confirmed): `tts_api_server.py:7174-7188` serves `static/index.html` at `/` and mounts `/static`, and `:7161-7170` injects the master API token into the page for loopback clients. It is loopback-only, but AR has its own voice pages, so this looks redundant (suspected) and it is a token-in-HTML surface (confirmed).
5. Possible start-up hazard from stray bytecode (suspected): `verify_comfy_custom_node_payload` raises "payload tree contains an unlocked file" for any file under `engines/comfy/preserved/omni_bridge` that is not in the manifest (`comfy_custom_node_payload.py:233-241`), and `ComfyPrivateSupervisor._prepare_roots` turns that error into a refusal to start ComfyUI (`comfy_private_supervisor.py:521-525`). The checkout holds 13 cp313 `.pyc` files there (plus 1 in `engines/comfy/upstream/comfy/__pycache__`, 30 in `engines/tts_server`). Whether installs and self-builds strip `__pycache__` I did not verify (`self_build_workspace.py:47` excludes it in its workspace copy).
6. Fixed numbers (confirmed, each a possible "should adapt at run time" item): ComfyUI port pool 18388-18399 (`comfy_private_supervisor.py:60-61`); start-up timeout 600 s (`:71`); resource lease 180 s (`:72`); default `cpu_memory_mb` 4096 (`:254`); I/O booking 64 and 32 MiB/s (`:696-697`); GPU headroom 1024 MB and minimum room 2048 MB (`:318-319`); extension acquisition deadline 180 s (`comfy_extension_worker.py:29`); catalog fetch 25 s and 6 h cache (`comfy_extension_catalog.py:25-26`); speech resource wait 30 s (`speech_effect_wait.py:33`, `:85`); speech lease 120 s (`speech_worker_resources.py:32`); `scale` count at most 16 (`tts_application_services.py:1982`); at most two Whisper sizes cached (`tts_worker.py:2418`); gateway `MAX_RETRIES = 3`, `MAX_JOB_AGE_HOURS = 72`, Whisper tolerance 80 (`config.py:250-256`); text limit 100,000 characters and 500 chunks (`tts_static_planning.py:31-32`); registry VRAM numbers per engine (estimates by design).
7. Model-specific special cases inside generic planners (confirmed): `comfy_placement.py:251-290` and `:381` hold tuned memory formulas for HuMo/Wan and LTX 2.5 video nodes and `_DEFAULT_ESTIMATE_MB` (`:32-40`); `speech_verification.py:24-28` hard-codes Kokoro voice-prefix and Edge voice-name language rules.
8. Very large single files (confirmed): `engines/tts_server/server/tts_api_server.py` 7,247 lines, `comfy_workflow_runtime.py` 3,977, `tts_application_services.py` 3,214 (the `manage` closure `:1613-2285` and `synthesis` `:2286-2897` are each several hundred lines in one function), `comfy_application_services.py` `workflows()` is one if-chain of about 480 lines (`:610-1092`).
9. The extension catalog reads the moving `main` branch of the third-party ComfyUI-Manager repository (`comfy_extension_catalog.py:20`); the code treats it as claims, not trust, and hashes the snapshot, so this is a note rather than a defect.
10. Naming: Comfy resource requests are labelled `workload_kind="omni"` (`comfy_private_supervisor.py:691`, `comfy_workflow_runtime.py:1658`) although ComfyUI is its own engine; the `OmniTTS` ComfyUI node uses the Omni speech service (`comfy_bridge.py:35`), not the `tts.*` gateway, so there are two separate speech paths.
11. `engines/tts_server/server/discovery.py` (436 lines) is the donor's "cross-app discovery" registry: the gateway publishes itself at start-up (`tts_api_server.py:404`) and offers `/api/peers` to list other apps (`:901`). I found no reference to it in AR's main server (`runtime_supervisor.py` has none), so it looks like donor baggage (suspected); its docstring still mentions `E:/tts_server/...` paths (confirmed).
12. Licence note: `engines/comfy/upstream` is GPL-3.0-only (per `config/product/comfy-source-transfer.json`); relevant if the portable release is shared.
