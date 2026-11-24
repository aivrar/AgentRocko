# Agent Rocko Linux VME optional dependency tranche

Date: 2026-08-30

## Outcome

The Linux VME dependency boundary is now explicit, machine-readable, and
fail-closed. This tranche did not inspect or import the separate Windows VME
build and did not download, install, execute, or probe any media tool.

`config/product/vme-optional-dependencies.json` is the exact inventory.
`contracts/product/vme-optional-dependency-ledger.schema.json` makes its
platform, one-Python policy, zero-effect proof, evidence hashes, classifications,
and blockers strict.

## Production-composed truth

### Shared NumPy/SciPy audio generation

The 36 NumPy/SFX recipes reuse `python.media-core`. Its current CPython 3.14.7
roots lock is exact-hash bound and has twelve roots, including NumPy 2.4.6,
SciPy 1.18.1, audioop-lts 0.2.2, and pyrubberband 0.4.0. Planning is an
immutable candidate-rootfs operation: it starts no command, performs no
download, and never mutates the running interpreter. There is no VME venv or
second Python.

The transferred composer remains AR-owned source. Current production rejects
every FluidSynth recipe before rendering, so qualification of the NumPy path
does not imply qualification of symbolic MIDI rendering.

### FFmpeg and FFprobe

FFmpeg and FFprobe are one common Linux media suite, not a VME optional pack.
The base-image recipe declares the `ffmpeg` operating-system package once, and
the VME render runtime independently resolves, hashes, and probes both
executables before work. The local image recipe does not exact-pin the package
version or final binary digests, so the ledger truth is
`runtime_identity_probe_required`, not a fabricated exact component lock.

## Visible non-installable gates

### MIDI Python graph

`python.vme-midi` is a new pending shared group. The retained versions
`mido==1.3.3` and `pyFluidSynth==1.3.4` came from a Windows CPython 3.13 donor
payload and therefore are evidence only. There is no Linux CPython 3.14.7 lock
or hash for this pair. The transferred MIDI renderer also still refers to
donor-only setup/bridge support modules; an AR-owned adapter must replace that
boundary before activation.

### FluidSynth native runtime

`vme.audio.fluidsynth` is visible in optional planning but remains
`pending_ar_qualification`. Local evidence does not identify an exact Linux
artifact URL, version/ref, archive and payload hashes, license, SBOM, or probe
evidence. The planner therefore returns a blocked no-effect plan. It does not
fall back to a host-global executable, a donor bridge, or an alternate Python.

### Default SoundFont

`vme.audio.soundfont` is a distinct managed-content candidate. Retained donor
evidence names `FluidR3Mono_GM.sf3`, 23,712,790 bytes, a MuseScore source pin,
and only a truncated digest prefix. That is not an artifact identity. Until an
exact source URI, full digest, license notice, SBOM, and qualification evidence
satisfy the existing component-pack contract, this candidate is deliberately
non-installable and blocks FluidSynth.

### VME transcription

VME transcription now composes the existing `tts.transcribe` application
capability and `tts.whisper` component through the core in-process
`vme.transcription` application service. It does not install another Whisper
worker, dependency graph, model copy, or listener. The shared transcription
Python roots are exact in the five-root
`qualified-speech-transcription-cp314.lock` (SHA-256
`5a788214d97a5b1fbcff7c2471d23c51416d242b3488de89acab024c64f21213`),
but Whisper model identities remain unqualified. The adapter verifies the
persisted transcript artifact's operation, parent, producer, media type,
timing flag, task, and model-size lineage before strict timed segments or
deterministically grouped words can reach the existing revision-checked VME
subtitle authority. The adapter is core source, not an optional component;
`tts.whisper` is its only optional runtime/model gate.

## Boundaries retained

- Linux only; the separate Windows VME build is excluded.
- One direct product-owned CPython 3.14.7; no venv.
- No raw caller commands, binary paths, donor ports, or donor bridge execution.
- No network, download, install, process launch, FFmpeg invocation, GPU, WSL,
  model load, or UI work occurred in this tranche.
- No exact lock was authored from a repository identity, truncated digest, or
  Windows-only package observation.

## Verification

Focused schema, evidence-hash, shared-graph, optional-planner, and catalog tests
cover the exact qualified media plan and all pending gates: 21 tests pass with
the effect-bearing Linux assembler test deliberately deselected. The independent
first-run projection/schema seam passes once with its six unrelated cases
deselected. Ruff lint is clean for the bounded affected Python set, and the VME
plus shared-graph tests are format-clean. The tests do not invoke FFmpeg,
FluidSynth, a donor process, or an installer.

## Remaining work

1. Select and qualify one app-local Linux FluidSynth distribution through the
   native/component-pack authorities.
2. Produce an exact Linux CPython 3.14.7 `mido`/`pyFluidSynth` roots lock in a
   clean immutable candidate image.
3. Acquire authoritative full SoundFont provenance and qualify its exact
   managed-content lock.
4. Replace donor-only MIDI render support imports with one AR-owned bounded
   adapter and lifecycle.
5. Qualify exact selectable Whisper model identities so the completed
   `vme.transcription` adapter can truthfully accept requests.
