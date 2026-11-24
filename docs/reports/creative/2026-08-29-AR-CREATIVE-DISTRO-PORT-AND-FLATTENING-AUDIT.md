# Agent Rocko creative distro port and flattening audit

Date: 2026-08-29

Status: read-only source, contract, packaging, and qualification audit. No UI,
model/GPU workload, donor mutation, optional-component installation, portable
rebuild, or production-code repair was performed.

Superseded current-state note: the repairs and transfers recommended by this
snapshot were subsequently implemented. Read
`docs/reports/creative/2026-08-29-AR-CREATIVE-DISTRO-CONVERGENCE-REPORT.md` for current truth. The
4.5/10 rating below is retained as historical before-state evidence.

## Executive verdict

The three creative donors are **not yet fully ported into Agent Rocko**.

The current AR source has a strong unified foundation: one direct CPython,
one public ingress, private-worker lifecycle, H2 resources, common durable
operations, common artifacts, exact shutdown, and typed application services.
That common foundation is real and well tested.

The actual donor capability transfer is uneven:

- **TTS has the best source transfer.** The reviewed gateway/backend snapshot
  is nearly complete and preserves the donor's sophisticated pipeline logic.
  Its production dependency/model packs are not complete: only SpeechT5 has a
  retained real synthesis qualification on AR's Python.
- **Omni is primarily a control-plane/catalog transfer.** Comfy workflow
  control and one MiniMax Music 3 runtime exist, but most Omni engines and
  their sophisticated loaders/routers are not in AR.
- **VME has a good project/timeline authority, not a complete editor port.**
  Project persistence, media identity, timeline mutations, revisions, events,
  and a shared finishing service exist. The donor's full timeline compiler,
  effects, animation, beats, subtitles, local Audiogen system, and most of its
  production tools have not been transferred.
- **Dependency flattening is architectural and partially qualified, but not
  operationally complete.** The base distro is correctly lean. A large shared
  Python union was qualified separately, but creator dependency groups and
  production install drivers remain pending.

The honest overall rating for the complete three-donor, non-UI creative port is
approximately **4.5/10**. The shared integration foundation is much stronger,
approximately **8/10**, but the foundation must not be mistaken for completed
creator behavior.

## Audit scope and evidence

The audit compared current AR source and packaging against:

- `E:\tts_server` and its maintained API/source inventory;
- `E:\linux\template\app\apps\Omni_Studio` and its maintained API/source
  inventory;
- `E:\video-maker-editor`, the authoritative Linux-capable VME source;
- the AR complete donor appendices, transfer ledger, dependency audit,
  pre-UI convergence plan, ADR-backed foundation documents, current source,
  tests, package locks, optional-component catalog, and retained qualification
  evidence.

The separate VME Windows build remained excluded.

The previous proportional source gate remains the current broad regression
evidence: **1,727 passed, 6 expected skips, and 399 subtests**, plus clean Ruff
and Python compilation. This audit did not repeat that full suite or load any
model because the donor systems already have extensive test histories and the
current task was transfer/integration analysis.

## Ratings by boundary

| Boundary | Rating | Direct finding |
|---|---:|---|
| Unified port/lifecycle/resource/artifact foundation | **8/10** | Strong shared architecture, exact private-process ownership, one ingress, and coordinated shutdown. |
| TTS reviewed backend source preservation | **9/10** | Reviewed modules, 87 route declarations, and all inference adapter functions are retained; AR changes are chiefly packaging, security, and lifecycle adaptations. |
| TTS installable/live engine coverage | **2/10** | Gateway and SpeechT5 have real AR evidence; the other synthesis/model packs remain unqualified for production installation. |
| Omni engine/runtime transfer | **3/10** | Twelve-family catalog and placement exist; one engine is verified, two are contract-mapped, and nine are deferred. |
| Comfy control-plane transfer | **7/10** | Workflow validation, durable submit/status/events/cancel, output import, supervisor, H1/H2, and cleanup exist; Comfy itself and its asset ecosystem are not installed. |
| VME project/timeline foundation | **7/10** | Strong revisioned project/media/timeline semantics and artifact ownership. |
| Full VME donor feature parity | **4/10** | Advanced editor/render semantics, Audiogen, beats, subtitles, effects/animation, and most tools/routes are absent. |
| Shared dependency flattening as a production feature | **3/10** | One-Python rules and a qualified union exist; creator group locks, install drivers, removal/reference accounting, and most live engines do not. |
| Authenticated remote creative API completeness | **5/10** | TTS/Comfy/core VME have useful v1 services. `omni.generate` is declared but unbound, and broad donor surfaces are not mapped. |
| End-to-end cross-suite creator journeys | **4/10** | Common artifacts make composition possible, but complete TTS/Omni/Comfy-to-VME journeys are not qualified. |

These ratings use different denominators deliberately. A copied and tested
gateway does not mean its nineteen optional synthesis engines are installable,
and a complete engine catalog does not mean the engines run.

## TTS transfer findings

### What transferred correctly

The TTS donor transfer is structurally strong.

- All fourteen files on the reviewed backend allowlist are present.
- Nine donor static assets are present.
- Nine backend modules are byte-identical to the current donor snapshot.
- The adapted files preserve **87 of 87** FastAPI route declarations.
- The worker preserves the complete inference-dispatch function set. The only
  definition replacement is the explicit AR runtime activation function in
  place of donor venv activation.
- The only removed gateway definitions are Windows-launcher shutdown helpers.

The transferred source retains the sophisticated donor behavior, including:

- engine-aware long-text chunking and normalization;
- chunk assembly, post-processing, profiles, format conversion, and the audio
  editor implementation;
- resumable jobs, chunk editing/rerun, cancellation, recovery, manifests,
  project output, SRT/timing, and Whisper verification;
- voice inventory/import and cloning inputs;
- worker-per-engine isolation, health, scaling, unload, load balancing,
  multi-device selection, timeouts, and process-group cleanup;
- the nineteen synthesis adapters plus Whisper transcription support.

The AR adaptations are appropriate and straightforward:

- direct `sys.executable` replaces donor venv selection;
- model override environments are explicitly disabled;
- only four named, AR-managed source directories may be added to `sys.path`
  and `PYTHONPATH` for engines whose source must remain importable by their own
  subprocesses;
- donor setup/auto-install is rejected during inference;
- paths move under AR state/cache/run/log roots;
- the private engine is loopback-only and AR owns public discovery;
- Windows launcher manipulation was removed;
- worker and gateway shutdown are owned by the AR supervisor.

This is explicit compatibility code, not hidden environment magic. Its
remaining risk is dependency qualification, not unclear control flow.

### What is incomplete

The source contains the adapters, but most adapters cannot yet be installed and
run from the distributable product.

- The optional catalog contains `tts.core` plus twenty engine/model records,
  all marked `pending_ar_qualification` in the production component catalog.
- SpeechT5 has a retained real CPU synthesis proof on direct CPython 3.14.7,
  but its production optional-pack installer is still not qualified.
- Kokoro, Coqui/Bark/XTTS/VITS, F5, Fish, Dia, Chatterbox, Qwen, VibeVoice,
  Higgs, Parler, OuteTTS, Voxtral/vLLM-Omni, VoxCPM2, CSM, Orpheus, Edge, and
  Whisper pack installation remain separate unresolved product gates.
- No current production driver installs the general Python/source/model packs.

The authenticated v1 service exposes the most important workflow operations:
catalog/status/devices/workers/voices, model load/unload/scale, voice import,
dry-run/submit/status/cancel, verification, chunk edit/rerun, SRT generation,
artifact import, and transcription.

It does **not** yet expose every donor API capability remotely. Missing or
intentionally unmapped v1 behavior includes much of voice rename/delete/audio,
individual worker administration/logs, job list/recover/delete/zip/chunk-audio,
TTS project administration, donor diagnostics/maintenance, and the complete
audio-editor operation family. Some of this remains available only through the
loopback legacy projection, while non-loopback clients are restricted to the
authenticated v1 API.

### TTS conclusion

The sophisticated TTS code did make it over. The incomplete portion is mainly
product packaging, dependency/model qualification, secure remote surface
completion, and per-engine real execution—not loss of the donor's core gateway
implementation.

## Omni and Comfy findings

### What transferred correctly

AR has a useful Omni/Comfy foundation:

- a strict catalog of **12 engine families and 49 variants**;
- distinct placement semantics for dedicated workers, standalone sharding,
  component split, staged execution, replicas, and explicit CPU offload;
- weight-free analysis based on AR-observed resource truth;
- a private Comfy supervisor that requires the direct AR Python, loopback
  ports, exact process identity, H1/H2 admission, renewal, adoption, and cleanup;
- API-format Comfy workflow validation, durable exactly-once submission,
  queue/history projection, events, cancellation, and streamed artifact import;
- one source-forward MiniMax Music 3 runtime with a retained real GPU
  load/generate/unload/zero-survivor qualification.

The Comfy control plane is good non-voodoo code: bounded graphs, exact instance
identity, explicit ambiguity states, exact cancellation rules, and no generic
public proxy.

### What is incomplete

The catalog reports the actual implementation gap clearly:

- `minimax_music3`: **verified**;
- `ace_step` and `audio_lab`: **contract_mapped**;
- the other nine engine families: **deferred**.

AR's Omni engine directory contains only the MiniMax runtime/worker adaptation.
The donor's large and sophisticated implementation families are absent,
including:

- ACE-Step loaders and the generate/rank/A2A/repaint/edit/extend/cover/
  vocal-to-BGM/lyric-to-vocal/analyze/LoRA surface;
- Audio Lab load/generate/rank/A2A/inpaint/unconditional/score/VAE surface;
- the general multimodal worker for AnyGPT, MiniCPM-o, Moshi, Nemotron, Qwen
  Omni/Qwen3-Omni, MOSS TTS, and MOSS sound effects;
- donor Comfy assets, node/extension management, model registry/install,
  workflow library/templates/search/import, previews, and WebSocket/proxy
  compatibility behavior.

ComfyUI source, custom nodes, models, and dependency content are not installed
in the retained product. The control plane was qualified against fixtures and
exact child-process behavior, not a real installed workflow/model.

### Native API integration defect

`omni.generate` is declared in the application-service catalog and generated
OpenAPI, but the production composition binds only `omni.manage`. There is no
`ApplicationServiceBinding` for `omni.generate`.

MiniMax load/generate/unload currently uses loopback legacy routes in
`served_ui.py`. Those routes are disabled for non-loopback ingress, so the one
verified Omni engine is not yet available through the authenticated native v1
generation capability promised to independent remote clients.

MiniMax output is served from an AR-managed output path through a legacy URL,
but it is not imported into the common content-addressed artifact authority.
That means it does not yet compose with VME through the same stable artifact
identity path used by TTS and Comfy.

### Omni conclusion

The catalog, placement, Comfy workflow control, and one engine are real. The
full Omni creative distro is not ported. Most sophisticated donor engine code
has not yet moved into AR.

## VME transfer findings

### What transferred correctly

AR has built a solid VME data and command core:

- AR-owned current and named project persistence;
- revision/change-token optimistic concurrency;
- immutable artifact-backed media-bin identities with reference retention;
- seventeen command types covering media registration/removal, atomic
  artifact-plus-clip insertion, tracks, clips, transitions, placeholders,
  timeline replacement, output settings, and compounds;
- preview/apply separation, durable idempotency/recovery, inverse descriptions,
  and ordered generation/cursor events;
- one `media.finish` runtime shared by `vme.render`, with bounded FFmpeg/
  FFprobe arguments, H2 resource ownership, cancellation, recovery, technical
  validation, immutable output, and processing manifests.

The project schema deliberately preserves forward-compatible advanced
dictionaries without pretending they are rendered.

### What is incomplete

The donor surface is much larger: **159 routes, 46 orchestrator tools, and 51
Audiogen recipes**. AR did not transfer those wholesale, which is correct for
architecture, but equivalent capability has not yet been rebuilt.

Missing major behavior includes:

- the real project/timeline-to-FFmpeg compiler and render-contract parity;
- clip/track effect stacks, keyframes, transforms, blend/composition behavior,
  intro/outro handling, interpolation/upscaling, transitions, and preview;
- subtitle import/render and TTS timeline/batch workflows;
- beat analysis, beat sources/reactors, and automated edit behavior;
- media thumbnails, waveforms, audio analysis, and broader media-library tools;
- all 51 local NumPy/FluidSynth music and SFX recipes and their setup/runtime;
- the donor's production/orchestrator tools, skills, and AI media workflows.

The current `vme.render` binding is the shared finished-media service. It can
trim/transcode/remux/finish immutable media and replace/add/extract audio, but
it does not compile and render an AR VME project timeline. The catalog summary
therefore needs to remain read together with its `qualified_with_limits`
status; it is not full donor render parity.

The schema flag `full_timeline_semantics_qualified=true` means core typed
timeline storage/mutation semantics, not every donor effect or render
semantic. That name is broader than the evidence and should be clarified in a
future truth-contract repair.

### VME conclusion

The reliable document/command foundation made it over. Much of the
sophisticated creative editor implementation did not.

## Shared dependency flattening findings

### What is correct now

- No repository-root `venv` or `.venv` exists.
- Production and creative supervisors explicitly require the current direct
  Python and reject venv/alternate-Python execution.
- The fresh distro installs checksum-locked CPython 3.14.7 directly under
  `/usr/local`.
- The lean base lock contains only PyYAML and setuptools; FFmpeg, FFprobe,
  audio/native tools, and runtime libraries are installed once at the system
  level.
- A separate `qualified-foundation-cp314.lock` proves that a large shared union
  can resolve and execute representative TQ, Torch/vLLM, Transformers,
  Diffusers, ONNX, browser/data, and common audio behavior on one Python.
- SpeechT5 and MiniMax Music 3 each have retained real evidence on that direct
  Python without a venv.

### What is not complete

All five declared shared dependency groups are still
`pending_ar_qualification`:

- `system.media-core`;
- `system.native-build`;
- `python.accelerated-inference`;
- `python.media-core`;
- `python.comfy-stack`.

The optional catalog contains 32 components, only two of which are marked
qualified (`inference.vllm` and `cli.codex`). All Omni, Comfy, TTS, and TTS
model components remain pending in the production install catalog.

The component service explicitly reports that general Python/source/model
drivers are not qualified. Only separately qualified native-archive locks have
a production execution driver. Therefore:

- AR cannot yet install the complete creator dependency graph on demand;
- shared-group planning can deduplicate names, but it cannot yet perform the
  reviewed install/update/rollback/removal lifecycle for those groups;
- complete locks/SBOM/license receipts and reference-aware shared-blob/model
  removal are incomplete;
- the old donor override directories were correctly rejected, but equivalent
  compatible package sets for most engines have not yet been proven;
- shared Qwen/Whisper/codec/model content is not yet reference-counted and
  deduplicated across TTS and Omni as a completed product feature.

The large qualified foundation lock is valuable compatibility evidence, but it
is not the lean rootfs lock and is not a production optional-component lock.
Calling the creator libraries “flattened” today would overstate the result.

## Cross-suite integration findings

### Strong integration already present

- one application-service registry for direct in-process callers and one
  authenticated public API on port 10190;
- AR invokes service handlers directly in process, while independent clients
  use the same capability definitions remotely;
- private TTS, MiniMax, and Comfy listeners are implementation details;
- one resource broker, one private-worker authority, one operation/logging
  substrate, and one whole-product shutdown owner;
- TTS and Comfy outputs can enter the common immutable artifact store;
- VME accepts stable artifact identities rather than donor filesystem paths;
- shared finishing consumes and publishes common artifacts;
- focused lifecycle evidence covers exact cleanup, and prior real TTS/MiniMax
  qualifications ended with zero owned survivors.

### Integration still missing

- no retained end-to-end qualification takes a real TTS output artifact into a
  VME timeline and produces a rendered project result;
- no retained end-to-end qualification takes a real Comfy/Omni image, video,
  or audio result into VME;
- MiniMax output is not yet normalized into the common artifact store;
- no normalized native Omni generation operation/job/artifact service exists;
- VME cannot yet compile its own timeline to the shared renderer;
- mixed TTS + Omni/Comfy + VME resource scheduling, cancellation, restart,
  artifact lineage, and whole-product shutdown have not been qualified as one
  real workload;
- full donor API equivalence is not exposed remotely even though the one-port
  architecture is in place.

## Non-voodoo code assessment

The new AR integration code generally follows the requested rule:

- contracts and allowlists are explicit;
- paths, ports, identities, sizes, resources, and lifecycle transitions are
  bounded;
- private effects are fenced before execution;
- lost upstream outcomes are marked indeterminate rather than guessed;
- exact process cleanup precedes resource release;
- unavailable and unqualified states fail closed.

The main technical debt is not fancy metaprogramming. It is incomplete product
coverage and some retained donor monoliths:

- the TTS gateway remains a large donor module with globals and threaded
  background behavior, but this is known, extensively tested donor code and AR
  changes around it are narrow;
- four TTS engine source roots may be explicitly injected for importability;
  each still needs a pinned, qualified source record before installation;
- legacy loopback compatibility and native v1 application services currently
  coexist, so capability ownership must be finished before the legacy surface
  can be reduced safely.

No evidence from this audit justifies creating a separate Python or venv now.
Any future exception must still be narrow, named, reproduced, and explicit.

## Highest-priority gaps, in recommended order

1. Reconcile capability truth: bind or mark `omni.generate` unavailable in the
   native product surface, clarify VME render/timeline qualification wording,
   and distinguish runtime-adapter qualification from install-pack status.
2. Build production shared creator locks and transactional Python/source/model
   drivers for `python.media-core`, `python.comfy-stack`, and the relevant
   accelerated group without copying donor environments.
3. Normalize MiniMax execution through durable Omni operations and common
   artifacts on the authenticated v1 API.
4. Transfer and qualify Omni Audio Lab and ACE-Step, then the general standalone
   Omni worker families, preserving their distinct placement semantics.
5. Turn the retained TTS adapters into installable qualified packs in compatible
   dependency clusters, preserving all engine-specific schema fields.
6. Transfer VME Audiogen and the real timeline compiler before claiming full
   render parity; then add effects, animation, beats, subtitles, previews, and
   remaining media tools in bounded slices.
7. Qualify real cross-suite journeys and mixed shutdown/resource behavior.
8. Rebuild and relocate a fresh portable rootfs only after the selected source
   and optional-pack milestones are ready.

## Final answer

AR is integrating the creative distros in the correct architectural direction,
but it has **not yet brought all of their sophisticated functionality over**.
TTS source preservation is good; Omni engine transfer and full VME behavior are
the largest missing bodies of work. Shared Python/dependency flattening has a
credible foundation and two real engine proofs, but the production creator-pack
installer and most compatibility qualification still need to be built.
