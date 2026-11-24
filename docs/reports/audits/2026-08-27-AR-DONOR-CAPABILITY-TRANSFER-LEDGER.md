# Agent Rocko donor capability transfer ledger

Additional UI donor inventory: the six unqualified TQ shadow dashboards under
`E:\linux\template\app\apps\TQ_Server\isolated_side_work` are cataloged in
`docs/reports/harness/2026-08-27-TQ-ISOLATED-SIDE-WORK-DASHBOARD-INVENTORY.md`. They are design and
source donors, not completed live TQ capabilities and not separate applications
to append to AR.

Date: 2026-08-27

This is the durable migration authority for transferring reviewed capabilities
from the TQ, Omni, TTS, and VME Linux donor distros into one fresh Agent Rocko
Linux distro. Donor layouts, virtual environments, pins, public ports, VHDX
files, launchers, caches, credentials, models, and user data are evidence, not
payloads or architectural obligations.

## Product invariants

- AR owns one Linux distro, one lifecycle, one public loopback ingress at
  `127.0.0.1:10190`, and one directly installed CPython 3.14.7 runtime.
- Internal engines and workers may use AR-managed loopback listeners, but they
  are private implementation details, are never LAN-bound, and are cleaned up
  by AR shutdown.
- There is no venv by default. A narrow isolation exception requires a
  reproduced irreconcilable conflict plus an explicit decision and evidence.
- Shared dependencies are resolved and qualified together. Optional model
  weights and user data are managed content and are not embedded in the base
  distro.
- Every transferred capability gets an AR target, owned paths, lifecycle,
  rollback boundary, and executable qualification evidence.
- The separate VME Windows packaging/staging tree is excluded.

## Status vocabulary

- `verified`: transferred into an AR-owned target and exercised successfully.
- `in-progress`: source and contract are verified; AR adaptation is active.
- `blocked`: a concrete reproduced blocker prevents a safe transfer.
- `deferred`: deliberately outside the current slice, with no claim of
  qualification.

## Transfer records

| Donor capability | Authoritative source and contract | AR target | Status | Qualification and remaining risk |
|---|---|---|---|---|
| TQ typed orchestration, contracts, restart/review/evidence authorities | `E:\linux\template\app\apps\TQ_Server`; TQ ADR 0020 and maintained tests/docs | `src/agent_rocko`, `contracts`, and AR foundation tests | verified | Foundation tests and post-union TQ runtime probes pass. No TQ runtime image, operator database, chats, credentials, caches, or generated output transferred. |
| TQ tool catalog, permissions, effect receipts, and provider tool loops | TQ live/strict tool runtimes and maintained tests/docs | `mediated_tool_*`, `model_tool_contracts.py`, `mediated_model_tools.py`, provider adapters, H1/H2/H3 authorities, ADR 0024 | verified | One sealed bounded AR catalog, exact routing/lease/operation checks, durable approvals, prepared/terminal receipts, immutable results, replay/ambiguity handling, finite provider turns, and headless/MCP control pass. A live CPU-only Codex CLI run completed one AR-mediated file-hash call with zero survivors. The verified slice is intentionally narrow; broader safe tools remain in progress. |
| TQ shared ML/capability substrate | TQ dependency evidence and capability tests | AR direct CPython plus `packaging/linux/requirements` | verified | Clean CPython 3.14.7 qualifier passes `pip check`, TQ capability regressions, real Torch CPU/GPU execution, Transformers inference, and vLLM import/platform. Controlled vLLM model execution remains deferred to a managed fixture. |
| TQ isolated operational dashboards and model-meter concepts | six `isolated_side_work` products, their schemas/reducers/fixtures/tests, and `tq_dashboard_control_panel_ideas.md` | `src/agent_rocko/observability.py`, product schemas, authenticated application services, ADR 0037 | in-progress | One content-free durable authority now owns normalized events, generation/cursor history, correlation indexes, collector health/freshness/completeness/watermarks, exact metric semantics, safe logs, host/H2 reads, application audit, and optional harness model metering. The six fixture UIs are not live or copied. Context/memory, training, governance/incident/update, and evaluation/regression adapters remain explicitly unavailable until connected to real AR authorities. |
| TQ/Omni/TTS optional installation and update behavior | TQ vLLM/llama.cpp/Codex/Grok setup and update paths; Omni setup/Comfy/Audio Lab/ACE-Step pins; TTS `install_model.sh` and model catalog | `config/product/optional-components.json`, `src/agent_rocko/optional_components.py`, `component_application_services.py`, ADRs 0014/0038 | in-progress | Strict catalog, lean first-run contract, authenticated read/manage services, dependency-deduplicated no-execute planning, expensive-work confirmation, update visibility, atomic installed state, CAS, restart, and operation logs are implemented. All entries are opt-in; unqualified targets fail closed. The exact-hash app-local native Codex lifecycle is qualified. Other production drivers, resumable transfer, complete SBOM/license handling, shared-blob accounting, repair/disable, and portable proof remain. |
| Unified native API, schemas, remote clients, and artifact transfer | TQ/TTS/Omni/VME API references and bridges are behavior donors only | application-service catalog/registry, generated OpenAPI/manifest, `contracts.read`, `AgentRockoClient`, common artifacts, ADR 0039 | in-progress | One authenticated 10190 native API now has deterministic generated routes, bounded cross-product examples, allowlisted schemas, stdlib invoke/SSE/replay/cancel/client CLI, and resumed range download with final hash. No donor gateway or private port is exposed. Harness/model routes still need their production application-service bindings, and base64 ranges remain a declared optimization target. |
| AR optional-component transactional execution | AR optional catalog/planner/state authority; donor installers are behavior references only | `src/agent_rocko/component_transaction.py`, transaction product schema, ADR 0015 | in-progress | Deterministic reviewed-plan binding, explicit driver registration, staged/live verification, one-revision state commit, reverse rollback, state-CAS restoration, bounded journals, restart recovery, operation logs, and a command-free managed-tree driver are verified. No donor command or real component ran. Production Python/native/CLI/content drivers, locks, integrity/update discovery, and live qualification remain. |
| TTS gateway contract, job pipeline, artifacts, editing, transcription, worker cleanup, and UI behavior | `E:\tts_server\server`; `E:\tts_server\API_REFERENCE.md` | `engines/tts_server/server`, supervised behind AR ingress | verified | Direct CPython 3.14.7 launch, AR-contained paths, private authenticated API, public routing through 10190, retired-installer rejection, shutdown, restart-safe rebinding, and zero-survivor cleanup pass. The typed AR surface covers model/worker state, synthesis/chunks/SRT/transcription, voice import/info/rename/delete/audio, job listing/recovery/delete/output/chunk/archive, and project listing/detail/delete/archive. Private paths are redacted, destructive calls require exact confirmation, effects are replay-fenced, and downloaded media is signature/hash verified into the common CAS. `model_content.py` blocks worker creation/model import unless current installed optional state and explicit owned regular files pass; worker startup/load and every synthesis/transcription request, plus gateway async/recovery/per-chunk execution, recheck the same state so cached models cannot outlive authorization. Blockers are path-free; Hugging Face inference is offline, Whisper uses exact local files, and Edge is the sole installed-state-gated network exception. Both donor install and recursive model-removal routes are disabled because product component transactions own state/content atomically. Donor cache/process maintenance remains excluded because AR owns those authorities. Evidence: `docs/qualification/2026-08-27-transferred-tts-engine-cp314.json`, `2026-08-27-product-lifecycle-cp314.json`, ADR 0035, ADR 0046, and `docs/foundation/tts-runtime-content-hardening-2026-08-31.md`. |
| TTS typed application services, voice consent, durable commands, transcription and common artifact lineage | transferred gateway schema/routes plus AR application/operation/artifact authorities | `src/agent_rocko/tts_private_api.py`, `tts_application_services.py`, product contract, ADR 0035 | in-progress | `tts.manage`, `tts.synthesize`, and `tts.transcribe` now use explicit private routes behind authenticated 10190; no generic donor proxy or private path is caller-controlled. Exactly-once submit, ambiguous-result fencing, owned status/events, consent-gated streaming voice import, fenced chunk/SRT commands, CAS audio/caption/timing/transcript import, redaction, and disabled-runtime truth pass. Path-free `project_name` plus optional `output_stem` now create only a contained donor-compatible grouping beneath the private project root; dry-run is filesystem-free, AR operation/CAS ownership is unchanged, and ordered VibeVoice CAS references remain on the existing `JOBS_DIR` seam. The complete TTS-named regression family passes 404 tests, one skip, and 46 subtests. Individual optional engines and portable Linux installation remain separate qualification gates. |
| TTS shared audio substrate | TTS runtime imports and audio operations | AR direct CPython and native packages | verified | SoundFile roundtrip, Librosa/SciPy resampling, noise reduction, loudness, Pydub parsing, Rubber Band time stretch, Numba JIT, Whisper mel/model construction, and FFmpeg pass. Managed pretrained model execution remains deferred. |
| TTS audio editor and shared creator audio operations | `E:\tts_server\server\audio_editor.py` at SHA-256 `0926518054647af122e095e19ba82f232949a353559b36af0e9e0adffb6638ca` | `src/tts_audio_core`, `media.audio`, common artifacts and VME timeline | verified | All 21 effect contracts, strict dependency failures, bounded peaks/dry-run/render, durable exactly-once state, interrupted CAS recovery without rerender, and immutable parent lineage pass. A disposable exact SoundFile dependency target exercised real WAV work and was removed; the installed-image qualifier now requires the same shared audio group. The edited artifact passes directly into VME preflight. No donor path, venv, port, model, or GPU is used. |
| TTS SpeechT5 synthesis engine | transferred TTS worker plus current shared Transformers and PyArrow 25.0.1 | direct AR Python worker and AR managed-content roots | behavior-verified; current pack deferred | Historical pinned model/vocoder snapshots and the official converted xvector fixture loaded on CPU. A valid mono 16 kHz WAV (4.744 seconds in the latest cold-worker run) was synthesized through public port 10190, retrieved as an artifact, unloaded to zero workers, and shut down with zero survivors. This remains valuable behavior/resource evidence, but it does not authorize the current flattened `tts.speecht5` target: the component pack is pending/non-installable and the new runtime guard blocks it until exact current installed state and owned files exist. Evidence: `docs/qualification/2026-08-27-speecht5-real-synthesis-cp314.json` and `docs/foundation/tts-runtime-content-hardening-2026-08-31.md`. |
| Other TTS optional synthesis/model engines | TTS worker implementations and model-specific source/package evidence | AR-managed optional engine/content catalog | deferred | Old override environments and repositories will not be copied. All local engines now fail before worker/device/model work unless their current optional component/dependencies and explicit owned regular files pass; direct Hugging Face/SNAC loaders are local-only and model/source fallbacks are removed. Kokoro's runtime construction is now bound to exact local config/weight files and a validated owned `<voice>.pt`, but package/CPython qualification is still pending. F5 is intentionally blocked before construction because no exact local vocoder asset is qualified; bounded non-empty `reference_text` prevents upstream auto-ASR. Edge alone remains network-backed and requires installed state for every catalog/inference attempt. Each model still requires an exact component pack, dependency delta, managed weights, load/infer/unload fixture, resource budget, and cleanup proof. The current official `kokoro` 0.9.4 metadata requires Python `<3.13`, so it was not silently downgraded or used to justify isolation; forward adaptation remains a separate review. |
| Omni workload process limits | `/opt/omni_studio/server/resource_limits.py` | `src/agent_rocko/runtime_limits.py`, used by AR TTS workers and future Omni workers | verified | CPython 3.14.7 raised the worker `RLIMIT_NOFILE` soft floor to 65,536. Optional cgroup v1/v2 placement, fail-closed placement errors, empty-only cache reclaim, and explicit unavailable-cgroup degraded mode have unit evidence. A real post-transfer SpeechT5 load/synthesis/unload regression passed with zero survivors. Evidence: `docs/qualification/2026-08-27-omni-workload-limits-cp314.json`. |
| Omni no-weight placement authority | `/opt/omni_studio/server/omni_placement.py` and maintained Omni placement runbooks | `src/agent_rocko/omni_placement.py` and ADR 0011 | verified | AR preserves three non-interchangeable families: dedicated single-device workers, standalone HF model sharding, and physical component placement. Live direct CPython 3.14.7/Torch 2.13/CUDA 13 evidence passed across the RTX 3090 and RTX 3060 using stable UUID joins and no model weights. Evidence: `docs/qualification/2026-08-27-omni-placement-cp314.json`. Concrete engines still need load/run/unload/cleanup proof. |
| Omni Comfy workflow lifecycle, symbolic compilation, and staged component placement | `E:\linux\template\app\apps\Omni_Studio\server` plus TQ `tools/comfyui_compiler.py` at SHA-256 `15E81D76F32AD11778C966E24CC4192D9A19CF11CB8979FB1EF7E4EAEDC3C6AA`, maintained Comfy API/runbooks and Omni operational reports | `src/agent_rocko/comfy_*.py`, common operations/artifacts, H1/H2, and authenticated application services on 10190 | in-progress | ADR 0032 qualifies the no-weight control slice: API-graph validation, live discovery, durable single-submit ambiguity handling, queue/history/progress/events, exact-safe cancellation, streamed CAS artifact import, direct shared-Python private launch, restart adoption, synthetic H2 ownership and exact cleanup. The later AR-owned symbolic compiler resolves deterministic IDs, live classes/defaults/dynamic inputs/named outputs/types, missing inputs, duplicate ownership and cycles against exact `/object_info`, with finite limits and no execution. It is available through `comfy.workflows` to direct, mediated-model, and remote clients. The donor gateway/proxy, 9200/8188 topology, venv, caches and outputs were not copied. A real installed workflow, remote artifact bytes, perceptual review, component/staged placement and Linux portable proof remain before `verified`. |
| Omni standalone model sharding | Omni model API and placement-strategy references | AR model placement authority and private workers | deferred | Must retain sharding semantics distinct from Comfy placement and audio workers. Needs controlled multi-GPU model fixture and full unload proof. |
| Omni dedicated audio workers: MiniMax Music 3 | `/opt/omni_studio/server/minimax_music3_loaders.py`, its dedicated worker/router lifecycle, and official `MiniMaxAI/MiniMax-Music3` Diffusers contract | `engines/omni/server`, `src/agent_rocko/omni_runtime_supervisor.py`, lazy AR supervisor integration, and public `/api/minimax_music3/*` routes on 10190 | verified | Current stable Diffusers 0.40.0 replaced the donor's pre-release source override on the one direct Python. Pinned AR-managed content produced a 0.998-second stereo 44.1 kHz PCM-24 WAV first through the private worker proof and then through public port 10190. The public response exposed only an AR URL; public unload and UI shutdown closed 10190/18190/18291 with zero survivors. Evidence: `docs/qualification/2026-08-27-minimax-music3-real-generation-cp314.json` and `2026-08-27-minimax-music3-public-ingress-cp314.json`. The license must be presented before use. |
| Omni generic 12-engine worker, ACE-Step, Audio Lab, MOSS, and standalone loaders | `E:\linux\template\app\apps\Omni_Studio\server` at commit `0d03820f443e74b34fae5b604a1924157ba80505` | `engines/omni/server`, catalog, transfer manifest/schema, and installed-image qualification | in-progress | Seven reviewed source files, 12 engine IDs, and 50 private routes are transferred with exact donor/adapted hashes. Direct Python, AR roots, offline defaults, private token, loopback listener, and explicit remote-code opt-in replace donor venvs/overrides/public gateway behavior. A real no-weight idle worker passed authenticated health, unauthenticated rejection, and zero-survivor stop without GPU use. Eleven non-MiniMax engines honestly remain `source_transferred`: optional dependency/model packs, the H2 production supervisor, typed engine adapters, model execution, artifact import, unload, and cleanup remain before verified. See ADR 0045. |
| VME project-v1 current/named persistence | `E:\video-maker-editor\bridge_project.py`, `bridge_services/projects.py`, `docs/project_persistence_contracts.md`, and `docs/project.schema.json` | `src/agent_rocko/vme_project_store.py`, product contract, ADR 0012, and `/api/project/*` on 10190 | verified | Direct CPython 3.14.7 public-ingress proof passed current save, SHA-256 change-token CAS, named revision CAS, deliberate 409 conflict, atomic backup/recovery tests, restart persistence, guarded delete, path containment, private-path redaction, and UI shutdown with port closure. No VME listener, donor runtime, new dependency, venv, or second Python was added. Evidence: `docs/qualification/2026-08-27-vme-project-public-ingress-cp314.json`. |
| VME library, media ownership, full-production assembly, canvas, timeline semantics, render and FFmpeg behavior | verified Linux donor commit `189789d69f07392d7876077d41658c2a35747a5d` plus current dirty-tree `bridge_ai_production.py` frozen at SHA-256 `F75C241BEAB4EB64B3B51A35999DF2F0880860564D0D44BE042FC4D885419142`; render contract v2 and maintained creator-suite integration reference | AR media/timeline domain, common artifacts, `src/agent_rocko/vme_production.py`, typed application services, shared finished-media workers, `src/vme_core` | in-progress | Core media registration, stable artifact ownership, tracks/clips/transitions, output state, preview/apply CAS, command recovery, inverses, events, project create/replace/delete, the exact 22-transition render contract, absolute-timeline preflight/manifest semantics, shared CPU finished-media execution, and the full 82-file Audiogen composer core have AR-owned source/tests. `production_preview` and idempotent `production_create` now assemble up to 32 shots and 32 audio tracks with donor motion/look/text/audio/transition semantics using only immutable AR artifact IDs; reference rollback is proven on failed creation. NumPy/SFX audio renders publish directly into CAS; FluidSynth remains explicitly blocked pending the shared binary/SoundFont pack. The bounded donor-exact static pixelate, posterize, edge-detect, emboss, glow, lens-distortion, and mirror effects, static blur, brightness/contrast, chromatic aberration, vignette, saturate, temperature, grain, sharpen, cinematic, and scanlines parity, and qualified transparent key-color tranche now compile through the existing VME authority; all other advanced project-to-FFmpeg effect/animation/beat/subtitle execution and perceptual output remain incomplete. `E:\video-maker-editor-windows` and Windows staging artifacts remain excluded. |

## Active TTS source allowlist

The first TTS transfer copies only these reviewed runtime source assets from
`E:\tts_server\server`:

- `audio_assembler.py`
- `audio_editor.py`
- `audio_processing.py`
- `audio_profiles.py`
- `config.py` (then replaced with AR-owned runtime/path policy)
- `discovery.py`
- `job_manager.py`
- `pathsafe.py`
- `sidecar_paths.py`
- `text_utils.py`
- `tts_api_server.py`
- `tts_worker.py`
- `worker_manager.py`
- `worker_registry.py`
- `static/`

Explicit exclusions are donor `setup.sh`, `install_model.sh`, donor tests that
encode old packaging, top-level bridge/launcher/binaries, `linux/`, `wsl/`,
venvs, overrides, repositories, models, voices, secrets, outputs, project
output, caches, and discovery/runtime state.

## TTS adaptation and rollback boundary

The imported engine is a reviewed source snapshot, not a live link to the
donor. AR replaces its distro/path validation, direct-Python selection, data
roots, model/override policy, internal listener policy, and lifecycle wiring.
Rollback is removal of the AR-owned `engines/tts_server` snapshot and its
supervisor registration; it never modifies or depends on the donor tree.

The gateway transfer passed its required direct CPython 3.14 execution,
loopback-only binding, no-venv, AR-path, authenticated API, public-ingress,
qualified-worker, artifact, unload, UI shutdown, and zero-survivor checks.
This verifies the gateway and SpeechT5 record only; other model rows remain
deferred until they pass equivalent evidence.

## SpeechT5 managed-content record

- Python dependency delta: `pyarrow==25.0.1`; all other imports come from the
  one qualified shared runtime.
- Model: `microsoft/speecht5_tts` at
  `30fcde30f19b87502b8435427b5f5068e401d5f6`.
- Vocoder: `microsoft/speecht5_hifigan` at
  `bb6f429406e86a9992357a972c0698b22043307d`.
- Speaker vectors: `Matthijs/cmu-arctic-xvectors` official
  `refs/convert/parquet` commit
  `36e87b347a6a70f0420445b02ec40c55556f9ed7`; 7,931 rows, width 512.
- Preparation authority:
  `packaging/linux/prepare_speecht5_content.py`.
- Model content remains optional managed state and is not embedded in the base
  rootfs.

## MiniMax Music 3 managed-content and runtime record

- Shared Python dependency delta: stable `diffusers==0.40.0`,
  `importlib_metadata==9.0.0`, and `zipp==4.1.0`; Torch, Transformers,
  Accelerate, SoundFile, Hugging Face Hub, and all CUDA libraries remain the
  already-qualified shared packages.
- The donor's 0.40.0 development source override and all donor venv/runtime
  directories are excluded.
- Model: `MiniMaxAI/MiniMax-Music3` at
  `bd348f9c49ea3c1b39f33ace3436f8fad435f24e`.
- The AR allowlist contains the Diffusers modular pipeline subset only: 78
  files and 28,517,647,673 bytes in the qualified download. The duplicate
  SGLang checkpoint layout is excluded.
- Preparation authority:
  `packaging/linux/prepare_minimax_music3_content.py`.
- License: `MiniMax-Music3 Community License`; the managed content retains the
  upstream `LICENSE`, and AR must present it before model use.
- The model is optional managed state outside the immutable base rootfs.
- A stable-Diffusers issue found during qualification required overriding each
  component spec with the local AR snapshot path and then checking all seven
  required components fail-closed. No network or donor cache is available to
  the worker at load/inference time.

## VME project persistence record

- Donor source/behavior reference: `E:\video-maker-editor`; the separate
  `E:\video-maker-editor-windows` packaging tree is excluded.
- AR target: `src/agent_rocko/vme_project_store.py`,
  `src/agent_rocko/vme_application_services.py`, the project and timeline
  product contracts, authenticated `/api/v1/vme/projects` and
  `/api/v1/vme/timeline`, plus loopback compatibility
  `/api/project/schema`, `/api/project/files`, `/api/project/current`,
  `/api/project/save`, `/api/project/load`, and `/api/project/delete` routes on
  port 10190.
- Dependency delta: none. The domain uses the Python standard library in the
  one direct CPython 3.14.7 installation.
- State: `/var/lib/agent-rocko/projects/vme` in the product; named and current
  projects remain AR-managed mutable state outside the immutable application
  source.
- Public responses omit private storage paths. Deletion requires a matching
  revision and explicit `confirm=true`.
- The project envelope now requires a bounded immutable-artifact `media_bin`;
  non-text clips use stable media IDs. Donor filesystem source fields are
  rejected. Deterministic project references protect used artifacts.
- Typed media/track/clip/transition/output commands support dry-run, exact
  optimistic concurrency, durable idempotency/recovery, affected identities,
  inverse descriptions, and ordered generation/cursor events.
- Core project and timeline command semantics are transferred and locally
  qualified. The donor-exact static pixelate, posterize, edge-detect, emboss,
  glow, lens-distortion, and mirror effects, static blur, vignette, saturate,
  grain, sharpen,
  cinematic, and scanlines parity, and the qualified transparent key-color
  tranche are separately bound through the existing compiler. All other
  advanced donor effects, animation,
  composition, subtitles, beat features, and exact timeline render parity
  remain unclaimed until their compiler/output/resource/perceptual/portable
  evidence passes. VME rendering continues through the shared
  `vme.render`/`media.finish` authority.

## Fresh portable rootfs record

- The current ADR 0024 artifact is canonical `linux/rootfs.tar.gz`, retained
  at `build/portable/AgentRocko-0.1.0-20260828-080134/linux/rootfs.tar.gz`
  through an NTFS hard link.
- Size: 1,241,047,040 bytes.
- SHA-256:
  `21874EE0C03D58E89171737F2E65FD620B9F2A2D461443D18E2926858B706025`.
- It owns one direct CPython 3.14.7 runtime, uses no venv or donor runtime, and
  excludes the build toolchain and optional heavy dependency/model graphs.
- Independent relocation proved installed imports, native lifecycle product
  data, first-start H2 configuration, exact component planning, and a clean
  product doctor. See
  `docs/qualification/2026-08-28-h6-native-lifecycle-relocated-portable-backend.json`.
- Independent relocation also proved the installed ADR 0024 mediated public
  exports and product contracts. The two failed precondition attempts and the
  final pass are retained as evidence; only the current portable generation
  remains under `build/portable`.

## Mediated TQ harness transfer record

- AR target: the `mediated_tool_*` modules, `model_tool_contracts.py`, provider
  adapters, routing policy 1.1.0, product contracts, headless API, MCP
  projection, and ADR 0024.
- Dependency delta: none. The slice uses the one AR Python and existing
  standard/core dependencies; it creates no venv, second Python, port, or
  ambient worker service.
- Authority: providers can request only projected definitions. H1 role and
  selected skill, H2 active lease/fence/owner, H3 operation/workload/attempt,
  exact arguments/catalog version, and durable approval determine execution.
- Recovery: prepared-without-terminal effects become indeterminate; terminal
  receipts replay without handler execution; provider observations resume
  without repeating inference after an approval pause.
- Live evidence: `codex-cli 0.150.1` completed two turns and one bounded
  `repository.file_hash` invocation with zero surviving resources/processes.
  See `docs/qualification/2026-08-28-mediated-tools-codex-cli.json`.
- Remaining: broader safe read/write/test/web/creator tools, H4-guarded
  mutations, safe concurrency/resource envelopes, broader provider evidence,
  and neutral competitor tasks.

## Omni engine catalog and shared finished-media record

- Donor evidence: current Omni server routers/workers/config, Omni operational
  and future-enhancer reports, `04-Omni_Studio.md`, and the VME FFmpeg/render
  planning contract. Donor trees remain read-only.
- AR target: `omni_engine_catalog.py`, `omni_application_services.py`,
  `finished_media_contracts.py`, `finished_media_runtime.py`, and the shared
  application-service bindings on the one public ingress.
- Omni status: twelve engine families and current variants are inventoried;
  placement semantics are preserved; catalog/analysis is transferred. Broader
  Audio Lab, ACE-Step, and standalone engine execution remains deferred until
  each optional adapter and output passes qualification.
- Media status: CPU audio and video finishing is an AR-owned shared service;
  VME uses the same runtime. Real WAV/MP4 execution, probing, immutable outputs,
  processing manifests, idempotency, explicit recovery, and H2 cleanup pass in
  source tests.
- Dependency delta: no Python package and no venv. FFmpeg/FFprobe are common
  qualified native system components; execution is blocked if either or H2 is
  unavailable.
- Excluded: donor public gateways/ports, donor venvs/runtime paths, arbitrary
  proxy/command/filter surfaces, the separate VME Windows build, learned
  enhancement claims, and visual UI.

## Ownership

Agent Rocko owns all targets and future changes after transfer. Donor trees
remain read-only references. This ledger must be updated whenever a transfer
status or architectural assumption changes.

## VME qualified static transparent key color

- Donor evidence: the retained `bridge_project.py` key-color normalization,
  `bridge_tools.py` fixed colorkey emission, and retained effects smoke chain.
- AR target: the existing production VME FFmpeg compiler/capability authority;
  no donor renderer or second effect framework was imported.
- Bound subset: ordered static clip/track `key_color`, transparent mode only,
  exact/defaulted color, bounded similarity/blend, normal blend, cut-only and
  transition-free composition, canonical strength 1, and zero/no spill.
- Fixed emission: `format=rgba,colorkey=0xRRGGBB:S:B`; caller expressions,
  keyframes, beat reactors, later enabled effects, arbitrary fields, and
  unqualified composition fail closed.
- Retained-unbound: matte, inverse/invert, spill suppression processing, and
  every broader dynamic/general chroma-key behavior.
- Evidence: the full 120-case compiler file includes one bounded two-layer CPU
  pixel render proving both transparent background reveal and non-key
  foreground survival; both exact donor ledgers remain machine asserted.

## VME bounded static mirror

- Donor evidence: exact retained `bridge_project.py` mirror normalization,
  `bridge_tools.py` RGBA GEQ helper/emission, the all-effect hookup smoke, and
  native dramatic smoke execution for horizontal, vertical, and quadrant.
- AR target: the existing production VME FFmpeg compiler/capability authority;
  no donor renderer or second effect framework was imported.
- Bound subset: ordered static clip/track `mirror`; finite/defaulted strength
  clamps to 0..2 and is inert at or below 0.001, otherwise only gating
  emission. Split center defaults to 0.5 and clamps to 0..1; mode is exactly
  horizontal, vertical, or quadrant with horizontal fallback.
- Fixed emission: `format=rgba` followed by donor-exact per-channel GEQ
  coordinate sampling, with alpha using the same mirrored X/Y coordinates.
  Caller coordinate/channel expressions, keyframes, beat reactors, and presets
  are not accepted as grammar.
- No UI, GPU/model/network work, dependency, service, process, port, cache,
  Python/venv, or framework is added.

## VME bounded static emboss

- Donor evidence: exact retained `bridge_project.py` bounds/defaults,
  `bridge_tools.py` edge-plus-contrast emission, the all-effect hookup smoke,
  and the retained Phase-2 native aggregate filter-chain proof.
- AR target: the existing production VME FFmpeg compiler/capability authority;
  no donor renderer, convolution engine, or second effect framework is added.
- Bound subset: ordered static clip/track `emboss`; finite/defaulted strength
  clamps to 0..2 and is inert at or below 0.01. Low/high default to 0.08/0.36,
  clamp to 0.01..0.5/0.05..1, and high is raised to low.
- Modes are wires, color, or canny with color fallback and fixed `colormix`.
  Contrast defaults to 1.12 and clamps to 0.1..3; mix defaults to 1 and clamps
  to 0..1. Fixed emission is `edgedetect` followed by
  `eq=contrast=contrast*max(0.1,mix)`.
- This preserves the donor's edge-plus-contrast meaning; it does not claim
  directional-convolution emboss, beat/keyframe/dynamic behavior, or caller
  expression grammar.

## VME bounded static glow

- Donor evidence: exact retained `bridge_project.py` glow defaults/bounds,
  `bridge_tools.py` RGB-to-HSL helper and fixed emission, plus the retained
  hookup and dramatic native smoke evidence.
- AR target: the existing production VME FFmpeg compiler/capability authority;
  no donor renderer or second effect framework was imported.
- Bound subset: ordered static clip/track `glow`; finite/defaulted strength
  clamps to 0..2 and is inert at or below 0.001. Radius, intensity, and color
  mix keep the donor defaults, clamps, strength scaling, and independent gates.
- Emission is fixed two-step `gblur`, bounded `eq`, and exact-`#RRGGBB` HSL
  `colorize` with white fallback. Caller enable/expression/keyframe/beat/preset
  fields never enter grammar.
- The focused acceptance gate is 147 compiler tests and 14 exact machine-ledger
  tests, with no additional native smoke or runtime surface.

## VME static grain fine-control upgrade

- Donor evidence: exact retained grain defaults/bounds and emission in
  `bridge_project.py`/`bridge_tools.py`, the hookup seed proof, and the Phase-2
  native `noise=alls=6:allf=u:all_seed=123` aggregate-chain proof.
- AR target: the existing `grain` compiler branch and existing capability; no
  new effect type, renderer, framework, or runtime surface was added.
- Missing/invalid noise uses bounded `strength*10`; explicit noise may emit at
  strength zero. Noise rounds before bounded blend opacity scales and rounds it
  again. Temporal/uniform use fixed >=0.5 t-then-u flags with `u` fallback;
  positive bounded seed alone appends `all_seed`.
- Caller flags, enable expressions, beat/keyframe fields, and presets never
  enter fixed compiler grammar. The focused gate is 158 compiler tests and 14
  exact machine-ledger tests; no additional native smoke was run.

## VME static sharpen fine-control upgrade

- Donor evidence: exact retained sharpen defaults/bounds and emission in
  `bridge_project.py`/`bridge_tools.py`, the hookup proof, and the retained
  Phase-2 native sample `unsharp=7:7:1.085:7:7:0.390`.
- AR target: the existing `sharpen` compiler branch and capability only.
  Omitted sharpness uses strength clamped to 0.1..3; explicitly present
  invalid/nonfinite sharpness defaults to 1. Kernel defaults to 5 and
  clamp/rounds to odd 3..11; chroma clamps to 0..3 and threshold to 0..1.
- Threshold above 0.001 applies exact donor sharpness/chroma attenuation before
  fixed three-decimal `unsharp`; strength zero remains active. Dynamic,
  keyframe, beat, and caller grammar remain excluded.
- The focused gate is 165 compiler tests and 14 exact machine-ledger tests;
  no additional native smoke or runtime surface was added.

## VME static cinematic grade parity correction

- Donor evidence: exact retained cinematic defaults/formulas and fixed emission
  in `bridge_project.py`/`bridge_tools.py`, plus the Phase-2 native sample
  `eq=contrast=1.400:saturation=0.750:brightness=-0.080`.
- AR target: the existing `cinematic` compiler branch and capability only.
  Omitted fields use donor strength formulas; present invalid/nonfinite fields
  use declared constants 1.16/0.86/-0.025; valid overrides remain unscaled.
- Strength zero emits neutral grade grammar. The existing `.62` production look
  compiles to `eq=contrast=1.099:saturation=0.913:brightness=-0.015` without an
  adapter change. Film-warm/cool and dynamic/keyframe/beat/caller
  grammar remain excluded.
- The focused gate is 173 compiler tests and 14 exact machine-ledger tests;
  no native smoke, production rewrite, or runtime surface was added.

## VME static scanlines fine-control parity

- Donor evidence: exact retained defaults/bounds and emission in
  `bridge_project.py`/`bridge_tools.py`; the Phase-2 native aggregate proves
  scrolling, flicker, thickness, opacity, and RGB split through FFmpeg.
- AR target: the existing ordered `scanlines` compiler branch/capability only.
  Strength supplies only the omitted/invalid opacity default; explicit opacity
  remains unscaled and may emit at strength zero. Spacing/thickness clamp and
  round, zero opacity is inert, and scroll speed/flicker/RGB split retain fixed
  donor grammar with one shared optional enable.
- Caller, beat, keyframe, preset, and enable expressions remain excluded. The
  focused gate is 181 compiler tests and 14 exact machine-ledger tests; no new
  native smoke, renderer, dependency, process, or runtime surface was added.

## VME static blur fine-control parity

- Donor evidence: retained `bridge_project.py` bounds and `bridge_tools.py`
  emission, the Phase-2 directional native sample, the default-box beat render,
  and the maintained Gaussian hook proof.
- AR target: the existing ordered `blur` compiler branch/capability only.
  Radius defaults to 5, clamps, strength-scales, rounds, and clamps again; zero
  effective radius is inert. Passes clamp/round to 1..3. Box, Gaussian, and
  directional modes retain fixed donor grammar.
- Zoom/radial remain explicitly donor aliases to `dblur`: centered values keep
  the bounded angle and center offsets beyond 0.001 derive a normalized angle.
  Caller, beat, keyframe, preset, and enable grammar, separate `zoom_blur`, and
  claims of genuine radial/zoom kernels remain excluded. The focused gate is
  194 compiler tests and 14 exact machine-ledger tests; no native smoke or new
  runtime surface was added.

## VME static vignette fine-control parity

- Donor evidence: retained normalization/bounds and exact static emission in
  `bridge_project.py`/`bridge_tools.py`; the hookup and Phase-2 smokes prove
  native render compatibility, including light/backward mode and centers.
- AR target: the existing ordered static `vignette` branch/capability only.
  Strength gates the vignette, omitted angle uses donor strength/intensity and
  spotlight formulas, present invalid angle falls back to 0.8, and valid angle
  stays unscaled. Modes, centers, and three-decimal grammar retain donor truth.
- Independent color mix can emit exact-hex/black-fallback HSL colorize at
  strength zero; both inactive gates emit nothing. Caller/beat/keyframe/preset/
  enable grammar stays excluded and the fixed manual-beat path is unchanged.
  The focused gate is 206 compiler tests and 14 exact machine-ledger tests; no
  native smoke or new runtime surface was added.

## VME static saturate parity correction

- Donor evidence: declared bounds/defaults and presence-aware normalization in
  `bridge_project.py`, exact static emission in `bridge_tools.py`, and the
  maintained hookup sample `eq=saturation=2.200`.
- AR target: the existing ordered static `saturate` branch/capability only.
  Omitted saturation uses bounded `1 + strength`; present invalid/nonfinite
  saturation uses constant 2; valid values clamp to 0..4 without strength
  scaling. Strength zero remains active and emission is fixed to three decimals.
- Caller/beat/keyframe/preset/enable grammar remains excluded and the fixed
  manual-beat saturation path is unchanged. The focused gate is 216 compiler
  tests and 14 exact machine-ledger tests; no native smoke or runtime surface
  was added.

## VME static temperature parity correction

- Donor evidence: retained declared bounds/defaults and presence-aware
  normalization in `bridge_project.py`, exact static emission in
  `bridge_tools.py`, and the Phase-2 native sample
  `colorbalance=rs=0.080:bs=-0.080:gs=-0.032:gm=-0.020`.
- AR target: the existing ordered static `temperature` branch/capability only.
  Omitted shift derives from bounded `strength - 1`; present invalid/nonfinite
  shift and tint use zero; valid -1..1 values remain unscaled. Strength zero is
  active and emission now matches the fixed donor three-decimal grammar.
- Caller/beat/keyframe/preset/enable grammar stays excluded; existing manual-
  beat paths are unchanged. The focused gate is 226 compiler tests and 14
  exact machine-ledger tests; no native smoke or runtime surface was added.

## VME static brightness/contrast parity correction

- Donor evidence: retained bounds/defaults and presence-aware normalization in
  `bridge_project.py`, exact emission in `bridge_tools.py`, hookup samples for
  omitted `.180/1.450` and explicit `.300/1.800`, plus the Phase-8 native
  static-effect render matrix.
- AR target: the existing ordered static `brightness_contrast` branch only.
  Omitted fields use the donor strength formulas; present invalid/nonfinite
  brightness/contrast use 0/1; valid bounded overrides remain unscaled.
  Strength zero remains active and emission is fixed to three decimals.
- Caller/beat/keyframe/preset/enable grammar stays excluded. The already-
  qualified manual-beat path is unchanged. The focused gate is 236 compiler
  tests; no native smoke or runtime surface was added.

## VME bounded static chromatic-aberration transfer

- Donor evidence: retained and original `bridge_project.py`/`bridge_tools.py`
  are SHA-256-identical; Phase-2 proves exact scaled shifts, wrap, fixed jitter
  gating, and native FFmpeg acceptance, with hookup and Phase-8 matrix coverage.
- AR target: the existing ordered static compiler/capability only. Offset,
  strength, angle, red/blue scales, edge threshold, and Python rounding produce
  fixed integer RGBA `rgbashift`; optional bounded jitter adds only the donor's
  fixed compiler-owned time gate. Zero effective pixels are inert.
- GEQ/keyframe/beat/preset/caller-expression paths remain excluded, and this
  alone qualifies no broader preset. The gate is 13 focused compiler tests and
  14 exact machine-ledger tests; no runtime, native smoke, process, dependency,
  GPU/model, service, port, or UI surface was added.

## VME static matte grade parity

- Donor evidence: retained presence-aware normalization and exact emission in
  `bridge_project.py`/`bridge_tools.py`, the named `matte.soft_print` values
  as a test vector, and maintained Phase-2 native FFmpeg proof.
- AR target: the existing ordered static compiler/capability only. Omitted
  contrast/saturation/brightness use donor strength formulas; present invalid/
  nonfinite fields use 0.9/0.92/0.04; valid bounded overrides stay unscaled.
  Strength zero emits neutral fixed three-decimal `eq` grammar.
- Film-warm/cool, dynamic/keyframe/beat/preset-registry/caller grammar remain
  excluded. The gate is 7 focused compiler tests and 14 exact machine-ledger
  tests; no runtime, native smoke, process, dependency, GPU/model, service,
  port, or UI surface was added.
