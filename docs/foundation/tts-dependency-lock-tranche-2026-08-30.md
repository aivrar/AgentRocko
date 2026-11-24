# TTS dependency-lock tranche

Date: 2026-08-30

## Outcome

Agent Rocko now has one strict machine-readable record for all 19 synthesis
engines and the separate Whisper transcription auxiliary:
`config/product/tts-engine-lock-status.json`. Its schema is
`contracts/product/tts-engine-lock-status.schema.json`, and the no-effect
planner is `src/agent_rocko/tts_dependency_locks.py`.

This is evidence and planning truth, not an installer. The retained donor shell
files remain inert. No package, weight, model, process, listener, GPU, WSL
distro, daemon, or virtual environment was used. All 20 entries are
non-installable and name the missing component-pack lock, exact file hashes and
sizes, license review, SBOM, and CPython 3.14.7 engine-runtime qualification.

## Exact shared rootfs inputs

All roots below are exact versions already present in the immutable
`qualified-foundation-cp314.lock`. They assemble only into a complete candidate
rootfs and activate only by whole-product replacement.

| Group | Exact roots | Evidence | Owners in this tranche |
|---|---:|---|---|
| `python.media-core` | 12 | shared-audio CPython 3.14.7 proof; amended SHA `12304fd0...` | TTS/Omni/VME shared media |
| `python.accelerated-inference` | 10 | shared-ML CPython 3.14.7 proof; SHA `81ec97b9...` | every local TTS synthesis engine except Edge, plus Whisper |
| `python.service-core` | 5 | shared-audio FastAPI route proof; SHA `3a9395bf...` | `tts.core`, `omni.core` |
| `python.speech-transcription` | 5 | shared-audio no-weight Whisper import/construction proof; SHA `5a788214...` | pending `tts.whisper` only |

The media lock now includes `audioop-lts==0.2.2`, required for Pydub on modern
Python, and `pyrubberband==0.4.0`, directly imported by the transferred audio
editor. Service-core is the shared private FastAPI/HTTPX/Pydantic/
python-multipart/Uvicorn substrate. It grants no extra public ingress.
Speech-transcription contains five exact runtime roots but no `base.pt`.

The union is 32 unique exact roots. It uses AR's one direct CPython 3.14.7,
forbids a venv, performs no live pip mutation, and contains no model content.

## Engine evidence inventory

The retained manifests expose 48 distinct source records, 25 full 40-character
source/content commits, 70 exact dependency pins, and 36 unresolved ranges,
bare requirements, or retained installer behaviors. Exact donor pins are
evidence, not proof that old Torch/Transformers combinations should replace the
new shared graph.

| Engine | Full refs | Exact pins | Unresolved specs | Current blocking emphasis |
|---|---:|---:|---:|---|
| Bark | 0 | 2 | 2 | Coqui/version and both weight refs unpinned |
| Chatterbox | 0 | 0 | 2 | package, source ref, and weight bytes unresolved |
| CSM | 1 | 0 | 0 | exact snapshot selector only; no file hashes/sizes |
| Dia | 2 | 4 | 7 | exact source/model commits; old Torch stack and DAC file hash unresolved |
| Edge | 0 | 0 | 1 | external-service contract and exact wheel unresolved |
| F5-TTS | 0 | 3 | 2 | selected primary files known; package/model refs and exact local vocoder asset unresolved |
| Fish Speech | 2 | 5 | 11 | exact source/model commits; broad runtime ranges and file truth unresolved |
| Higgs Audio | 4 | 15 | 0 | all retained commits/pins recorded; donor patch and shared-graph compatibility pending |
| Kokoro | 0 | 0 | 1 | package range and snapshot ref unresolved |
| Orpheus | 2 | 2 | 0 | model/codec commits recorded; file truth and Einops conflict pending |
| OuteTTS | 3 | 11 | 0 | source/model/codec commits recorded; patch and old Transformers stack pending |
| Parler-TTS | 3 | 4 | 0 | source/model/tokenizer commits recorded; old Torch stack pending |
| Qwen Omni TTS | 1 | 2 | 0 | snapshot commit recorded; BitsAndBytes/Torchvision compatibility pending |
| SpeechT5 | 1 | 0 | 2 | xvector dataset pinned; model/vocoder refs and bare packages unresolved |
| VibeVoice | 3 | 7 | 0 | source/model/tokenizer commits recorded; old Transformers stack and patch pending |
| VITS | 0 | 2 | 3 | automatic first-use weight download explicitly rejected |
| VoxCPM2 | 1 | 2 | 0 | model commit recorded; runtime/shared-Einops compatibility pending |
| Voxtral | 2 | 4 | 1 | model and overlay commits recorded; vLLM/mistral version conflict pending |
| XTTS v2 | 0 | 2 | 2 | Coqui/version and model snapshot unresolved |
| Whisper auxiliary | 0 | 5 | 2 | runtime proven; exact `base.pt` source/hash/size absent |

## Retained shared-base disposition

The old setup requested FFmpeg, eSpeak NG, SoX, Git, libsndfile,
Rubber Band, PortAudio development headers, Python development headers, a build
toolchain, one base venv, and per-model override trees. AR does not copy that
architecture:

- runtime media commands belong to the product rootfs and still need a fully
  versioned Linux system-package lock before `system.media-core` can qualify;
- headers and compilers are build-stage inputs and must not remain in the final
  distro;
- compatible Python packages are deduplicated through the four exact groups
  above;
- donor ranges and old exact pins remain solver/qualification inputs;
- base and per-model venvs/override site-packages are forbidden;
- a compatibility process boundary may exist only after a reproduced conflict
  and its own exact lifecycle proof. None is currently authorized.

## Precise completeness

- engine/auxiliary inventory: **20/20**;
- locally retained full source/content refs represented: **25/25**;
- exact shared CPython root locks in this TTS plan: **4/4**, 32 unique roots;
- actual TTS component-pack locks: **0/20**;
- entries with exact file hash, exact byte size, license set, and SBOM: **0/20**;
- entries qualified for weighted/model execution: **0/20**.

The remaining work is evidence-bound rather than a missing generic installer:
acquire or build reviewed artifacts outside the running product, record every
exact file/byte/hash/license/SBOM source, resolve each engine against the shared
CPython graph, then qualify the immutable image and weighted seam. Until then,
first-run and install planning must continue to show every TTS engine as
blocked.

The subsequent runtime boundary in
`docs/foundation/tts-runtime-content-hardening-2026-08-31.md` enforces this lock
truth during execution. Optional installed state plus explicit owned regular
files must pass before worker launch/model import; inference-side Hugging Face
acquisition is offline and Whisper uses exact local files. Edge remains the
sole explicit network-service exception and is still blocked by its pending
component target. Kokoro is bound to exact local model and voice files. F5 is
explicitly runtime-blocked before construction until an exact local vocoder is
qualified; a request cannot use its automatic-ASR fallback.
