# TTS runtime-content hardening

Date: 2026-08-31

## Outcome

The transferred private TTS runtime no longer treats an importable package, a
non-empty directory, or a model library's fallback behavior as permission to
acquire or execute model content. The gateway and worker share one fail-closed
policy in `engines/tts_server/server/model_content.py`:

1. the matching `tts.<engine>` optional component, its `tts.core` dependency,
   and every shared dependency group must be `qualified`, installed, current,
   and catalog-matched;
2. every declared runtime-critical model/source path must be a non-empty
   regular file below its AR-owned root;
3. the model root, each traversed parent, and each file must not be a symlink;
   and
4. a missing, empty, stale, disabled, unqualified, substituted, or
   catalog-mismatched target fails before model import or device work.

Blockers expose only safe component IDs and root-relative sentinel names. They
never include `AR_STATE_ROOT`, an absolute model/source path, or a caller's
temporary root.

This is a runtime guard, not an installer or qualification shortcut. The TTS
dependency inventory remains authoritative: all 20 engine/auxiliary entries
are non-installable until real component-pack locks, file hashes/sizes,
licenses, SBOMs, CPython 3.14.7 compatibility, and weighted evidence exist.

## Actual composed launch path

The only product-composed path is:

`agent-rocko serve`
→ `AgentRockoRuntimeSupervisor`
→ private loopback `tts_api_server.py`
→ `WorkerManager`
→ direct AR `sys.executable`
→ private loopback `tts_worker.py`.

`WorkerManager.spawn_worker()` evaluates the policy before allocating a port,
probing device capacity, opening a worker log, or starting Python. A direct
worker launch rechecks immediately after argument assignment and before source
activation, Torch/device probing, optional imports, or uvicorn startup.
`load_model()` rechecks before its already-loaded shortcut. Every `/infer` and
`/transcribe` request rechecks too, so a cached model cannot outlive component
disablement, removal, or catalog drift.

The gateway checks before decoding a reference, creating a job, spawning a
worker, or submitting an executor task. Async/recovery threads and every
private per-chunk request recheck current state. This adds no process,
listener, Python, venv, daemon, or runtime dependency.

## Local-only load behavior

- OpenAI Whisper size names resolve to explicit owned files. `large` maps to
  `large-v3.pt`. Gateway and worker pass that file path to
  `whisper.load_model`; neither passes a size plus `download_root`.
- Every direct Transformers, VibeVoice, VoxCPM, and SNAC `from_pretrained`
  call supplies `local_files_only=True` and an AR-owned local path.
- Voxtral no longer falls back from a missing local directory/tokenizer to a
  Hugging Face repository ID.
- XTTS, Bark, and VITS construct Coqui from explicit local checkpoint/config
  paths after the common regular-file preflight.
- Kokoro constructs `KModel` from the exact owned `config.json` and
  `kokoro-v1_0.pth`, then passes that object to `KPipeline`. A validated voice
  ID resolves to one owned `kokoro/voices/<id>.pt`; a bare voice name is never
  passed to Kokoro's Hugging Face fallback.
- F5 has known primary checkpoint/vocabulary sentinels but no qualified local
  vocoder asset. The common policy therefore blocks F5 before `F5TTS`
  construction. It also requires a bounded non-empty `reference_text` so the
  upstream automatic-ASR fallback cannot instantiate/acquire another model.
- Chatterbox, Dia, Fish, Qwen, Higgs, SpeechT5, Parler, OuteTTS, CSM, Orpheus,
  and their exercised sidecars have explicit runtime-critical file sentinels.
  A directory by itself is never sufficient.
- `HF_HUB_OFFLINE`, `TRANSFORMERS_OFFLINE`, and `HF_DATASETS_OFFLINE` are fixed
  to `1` in the gateway/worker application environment. Hugging Face telemetry
  and generic tracking are disabled. Child processes inherit the same policy.

The offline variables are defence in depth for indirect model-library calls;
they do not replace component state or exact-file checks.

## Edge external-service boundary

Edge is the sole declared network-backed TTS engine. It has no local model
weights and remains unavailable until `tts.edge`, `tts.core`, and their shared
groups are qualified and explicitly installed. A live voice-catalog request
rechecks that state before either using the cache or making HTTPS calls. An
already-running Edge worker rechecks it before every connectivity probe and
synthesis request, so disable/removal closes later remote attempts.

Readiness reports Edge as `network_service_configured`, with
`network_required=true` and `network_reachability=not_probed`; AR does not
claim service reachability without an explicit remote attempt. The offline
Hugging Face flags do not block Edge HTTPS.

## Error and resource behavior

- Explicit model-load requests fail with HTTP 409 when authorization/content
  preflight fails.
- Auto-spawn paths inherit the same manager rejection; no worker is created.
- Worker-side bypass attempts fail before Torch/GPU probing.
- Already-loaded synthesis and Whisper caches cannot bypass a later state
  change; every request performs a fresh state and regular-file assessment.
- Whisper cannot replace a missing or corrupt local checkpoint through an
  implicit download.
- F5 cannot silently initialize automatic transcription or a remote vocoder.
- Edge cannot make network traffic merely because its Python package imports.
- Setup status uses the execution policy rather than package discovery or
  directory heuristics. Failures are path-free bounded blockers, not inferred
  success.

The retained donor install and recursive model-removal endpoints are both
disabled. Optional-component transactions must change installed state and
managed content atomically. Voice/job cleanup remains separate user-content
ownership. The two retained background installer functions also raise
unconditionally before subprocess/import/install work, so direct internal
invocation cannot bypass the endpoint rejection. Cancel remains harmless. This
tranche did not run or revive a downloader/remover.

## Evidence

`tests/foundation/test_tts_runtime_content.py` and
`tests/foundation/test_tts_static_planning.py` provide bounded tests for:

- exact coverage of all 20 TTS engine/auxiliary IDs;
- Edge as the sole network-backed exception;
- installed/current optional state before content readiness;
- missing and empty regular-file rejection;
- Edge's installed-state-only/no-local-weight semantics;
- exact Whisper size-to-file resolution;
- explicit local Kokoro model/voice binding and unsafe voice-ID rejection;
- F5's honest local-vocoder blocker and bounded mandatory transcript;
- deterministic root, parent, and leaf symlink rejection;
- path-free missing/empty/symlink blocker projection;
- local-only direct Hugging Face/SNAC/Whisper/Voxtral seams; and
- gateway/worker startup, cached-request, async, recovery, and per-chunk
  preflight ordering;
- disabled private donor setup mutations; and
- inherited offline variables.

The two-file focused result is **37 passed**. The adjacent runtime-content,
dependency-lock, static-planning, donor-parity, and optional-component aggregate
is **62 passed**. Ruff is clean for all changed Python and focused test files,
and direct compilation succeeds. No network, download, install, model
import/load, GPU, WSL, daemon, listener, product/worker subprocess, venv,
second Python, UI, or external workload was used or touched.

## Remaining evidence

This closes only implicit runtime acquisition and external-service
authorization. It does not qualify a pending component, prove current CPython
compatibility for an engine, validate model quality, or supersede historical
weighted donor/SpeechT5 behavior evidence. Future qualification must install
an exact reviewed pack through existing authorities, then exercise
load/infer/unload/shutdown under H2 ownership with bounded resource and
zero-survivor proof.

F5 additionally needs an exact reviewed local vocoder identity, files,
hashes/sizes, and pack wiring before its constructor can be enabled. This is an
intentional blocker, not a stub or a request-time acquisition opportunity.
