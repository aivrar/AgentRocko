# ADR 0043: one direct Python and shared creator dependency graph

## Status

Accepted on 2026-08-29 for the non-UI unified Linux product.

## Decision

Agent Rocko uses one direct, product-owned CPython 3.14.7. Qualified creator
packages may not activate a virtual environment or insert an alternate
site-packages tree. Shared dependencies are assembled into an immutable
candidate rootfs, checked together, and activated only by whole-product
replacement; the running interpreter is never mutated.

`config/product/shared-python-graph.json` is the machine-readable ownership and
qualification record. `python.media-core` is shared by TTS, Omni Audio Lab,
the common audio editor, and VME audio. `python.accelerated-inference` is shared
by TTS, Omni, and optional inference engines. The singly owned
`python.vllm-runtime` group adds only `vllm==0.28.0` when `inference.vllm` is
selected; its Torch and accelerated roots remain shared through
`python.accelerated-inference`. These groups have exact CPython 3.14.7 root
locks constrained by the previously qualified foundation lock. Models, engine
source, SoundFonts, and other content remain separate content-addressed
optional packs and are not duplicated in Python dependency groups.

The 2026-08-30 TTS lock review retained that split. `python.media-core` gained
only the two roots already present in the clean shared-audio proof:
`audioop-lts==0.2.2` for Pydub on modern Python and
`pyrubberband==0.4.0` for the transferred editor's direct import.
`python.service-core` owns the exact FastAPI, HTTPX, Pydantic,
python-multipart, and Uvicorn roots shared by the private TTS and Omni workers.
`python.speech-transcription` owns the exact no-weight OpenAI Whisper runtime
roots. These are build-time rootfs graphs, not engine/model packs, and they do
not change the one-public-ingress rule.

The ComfyUI/Omni union remains a separate shared group only because its full
resolved graph has not yet passed the same clean-image qualification. That is
not permission to create a donor venv. A true compatibility conflict must be
recorded and qualified as a narrow process boundary before any exception can
exist; preference or donor layout is not sufficient evidence.

VME's symbolic renderer follows the same rule. `python.vme-midi` is pending
with no roots lock: mido 1.3.3 and pyFluidSynth 1.3.4 are Windows donor
observations, not Linux CPython 3.14.7 qualification. Native FluidSynth and
SoundFont content are separate optional packs and cannot be hidden inside the
Python group. The qualified shared transcription roots likewise do not make a
Whisper model pack qualified. The VME transcription adapter is core in-process
source rather than an optional pack; it remains unavailable until the singular
shared `tts.whisper` component and `tts.transcribe` runtime are qualified and
ready.

The static Omni/Comfy lock inventory records seven exact range mismatches
between the retained donor constraints and the newer qualified foundation
(`torch`, `torchvision`, `torchaudio`, `transformers`, `librosa`,
`huggingface-hub`, and `diffusers`). They are solver inputs only. They do not
prove runtime incompatibility and do not authorize a second interpreter,
virtual environment, or alternate site-packages tree. The next qualification
must solve and test current source in an immutable candidate rootfs first.

## Consequences

- one installation supplies compatible NumPy, SciPy, Torch, Transformers,
  Diffusers, audio, and codec packages to all qualified owners;
- optional planning deduplicates shared groups and performs no implicit heavy
  install or update;
- incompatible or unqualified groups fail closed instead of silently loading
  another Python tree;
- full model-pack and ComfyUI qualification remains independent of the shared
  substrate proof.
- all 19 synthesis engines and the Whisper auxiliary remain pending until an
  exact file/hash/size/license/SBOM component pack and driver are reviewed;
  retained donor commits and file selectors alone never imply installability.
- the narrow vLLM package-root qualification does not install vLLM into the
  lean core or connect reviewed selection to building, guardian promotion, or
  installed-state reconciliation.
