# Agent Rocko optional-component lock and installability truth

Date: 2026-08-30

## Outcome

This tranche advances the four-distro convergence without creating a second
Python, a donor virtual environment, or a false install promise. Agent Rocko
still targets one direct product-owned CPython 3.14.7. Qualified shared Python
groups are immutable candidate-rootfs inputs; they never mutate the running
interpreter.

First-run and component planning now distinguish four independent facts:

1. the catalog target is selected and qualified;
2. an exact component lock exists;
3. the matching lifecycle driver is composed;
4. every dependency and shared group has an activation path.

`execution_ready` is false unless all four facts and any expensive-work
confirmation are true. Detailed blockers are deterministic and bounded, with
explicit omitted counts instead of unbounded response growth. The original
catalog-only result remains visible as `selection_ready`. No component starts,
downloads, installs, or builds merely because it is displayed or planned.

At this close, Codex CLI is the only absent optional component with both an
exact component lock and composed matching driver. vLLM has a qualified Python
target but remains blocked because its opt-in immutable rootfs replacement
lifecycle is not yet composed. Pending donor components remain visible with
exact blockers rather than disappearing from the product map.

## One shared CPython graph

All exact roots below were retained from existing clean CPython 3.14.7
qualification evidence and remain constrained by
`qualified-foundation-cp314.lock`:

- `python.media-core`: 12 roots, lock SHA-256
  `12304fd0becb5ad9c182d208185327ed3eda9333d7a91fe7df256909747fe5e2`;
- `python.accelerated-inference`: 10 roots, lock SHA-256
  `81ec97b95a2540edf4a9635a9a36c23d7a235e863f16829f4511f9a1970a1436`;
- `python.service-core`: 5 roots, lock SHA-256
  `3a9395bffe1f221b217c7fbe48f16a8ce28fc12911afffc0fefb1e95b2b6cc41`;
- `python.speech-transcription`: 5 roots, lock SHA-256
  `5a788214d97a5b1fbcff7c2471d23c51416d242b3488de89acab024c64f21213`.

The service group is shared by TTS and Omni. The media roots are shared by TTS,
Omni, and VME. TTS model engines use the accelerated group rather than
duplicating Torch/Transformers. Whisper uses the common media and accelerated
groups plus the small transcription group. No group includes model weights,
engine source, SoundFonts, or credentials.

`python.comfy-stack` and `python.vme-midi` remain pending. Donor version ranges
and Windows package observations are evidence, not permission to create a
second environment.

## TTS truth

The strict TTS inventory covers 19 synthesis engines plus Whisper: 48 retained
sources, 25 exact commits, 70 exact dependency pins, and 36 unresolved specs.
Every one of the 20 component entries remains non-installable because a
complete component pack still needs exact files, sizes, hashes, licenses, an
SBOM, and qualification evidence. Zero fake pack locks were authored.

The no-effect TTS dependency planner composes this evidence with the optional
catalog and shared graph. It performs no download, install, model load, GPU
operation, process launch, or live Python mutation.

## Omni and Comfy truth

The strict inventory records seven candidate units and all 12 live Omni engine
families, including the ACE-Step and Audio Lab registries. MiniMax Music 3 has
one immutable repository revision but still lacks an exact selected-file
manifest. Comfy core, Manager, the retained bridge payload, Omni source, and
model/runtime candidates all remain pending where source trees, dependencies,
licenses, SBOMs, or exact weight identities are incomplete.

Seven donor-range/current-foundation mismatches are recorded as solver inputs.
They do not prove incompatibility and authorize no compatibility venv. The
qualified Omni/Comfy component-pack count is zero.

## Linux VME truth

FFmpeg and FFprobe remain one common base-image tool suite, not a duplicated
optional pack. Final distro executable identity must still be probed and
hashed. The exact shared media group supports the 36 AR-owned NumPy/SFX audio
recipes.

FluidSynth, its Python MIDI bindings, and the default SoundFont remain separate
pending units. A Windows-only version observation and truncated SoundFont hash
were rejected as insufficient identities. VME transcription must reuse
`tts.transcribe` and `tts.whisper`; it must not install a second Whisper stack.
The in-process `vme.transcription` adapter now performs that composition and is
part of the core product, so it is not represented as an optional install
payload. Its sole optional runtime/model gate is still `tts.whisper`.

## Remaining gates

- Compose a reviewed immutable rootfs build/replacement lifecycle for qualified
  opt-in Python components; do not add live `pip` mutation.
- Acquire and qualify complete TTS, Omni, Comfy, model, and content packs only
  when exact local or reviewed upstream evidence exists.
- Solve and clean-image qualify the Comfy union against the current shared
  graph before considering any narrowly isolated compatibility exception.
- Qualify exact selectable Whisper model identities before claiming
  `vme.transcription` accepts requests; the core adapter itself is complete.

## 2026-08-31 adapter amendment

`src/agent_rocko/vme_transcription.py` closes the adapter gate recorded above.
The obsolete driverless `vme.transcription` optional-component row was removed:
the adapter is core in-process composition, not downloadable content. Public
readiness now fails closed on the exact qualified-and-installed `tts.whisper`
state plus the live `tts.transcribe` and `vme.timeline` bindings. This amendment
does not close the separate immutable-rootfs lifecycle gap recorded in
`docs/reports/runtime/2026-08-30-AR-OPTIONAL-ROOTFS-LIFECYCLE-GAP-AUDIT.md`.

## Effect boundary

This tranche used static/CPU-only inspection and focused tests. It did not use
the GPU, WSL, a model, a donor daemon, FFmpeg, a browser, a public listener, a
download, an installation, a virtual environment, or UI work.

The independent installability review passed 16 focused tests with Ruff and
both strict schemas clean. The combined component, shared-graph, TTS,
Omni/Comfy, VME, API-contract, component-pack-composition, and portable-contract
set passed **83 tests** after regenerating the public schema manifest and
correcting its stale 47-to-48 capability assertion. Donor-specific reports
retain their narrower evidence counts and exact effect exclusions.
