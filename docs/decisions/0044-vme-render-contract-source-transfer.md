# ADR 0044: VME render-contract source transfer

## Status

Accepted on 2026-08-29 for the headless VME adaptation. Amended on 2026-08-30
when the project compiler was bound to the production render authority and on
2026-08-31 for the bounded manual-BPM strobe/vignette and immutable analyzed-
beat render transfers.

## Decision

Agent Rocko owns a source-forward copy of the tested VME animation and render
contract core from VME commit
`189789d69f07392d7876077d41658c2a35747a5d`. The copy lives in `src/vme_core`
and includes the exact `vme.render-contract/2` JSON asset, 22 transition
definitions, absolute-timeline transition planning, endpoint constraints,
pre-roll conflict detection, bounded render estimates, and content-safe render
manifests.

AR project media continues to use immutable artifact IDs. Only the private
preflight adapter resolves a verified CAS blob to a filesystem path, and the
public result contains no path. This transfer does not import the donor bridge,
Windows runtime, public port, storage authority, UI, or background job owner.

The transferred contract and the AR-owned FFmpeg graph compiler now feed a
dedicated `vme.render` authority. A caller selects an exact persisted project
revision/change token. The authority verifies CAS media, gathers trusted
FFprobe facts, compiles the timeline, materializes bounded auxiliary files,
runs FFmpeg through H2/native containment, verifies the result, and publishes
the MP4 plus a processing receipt to CAS. Callers cannot supply paths, native
arguments, filters, executables, or environment values.

This is qualified with limits, not a claim of complete donor parity. MP4 CPU
output is the current production profile. The deterministic manual-BPM subset
is qualified for transform/text/opacity and six expression-safe effect targets,
including the fixed capped donor `strobe.strength` and fixed dark/forward
`vignette.strength` expressions. `club_flash` is qualified whole.

The same compiler may consume an explicit timeline-level `audio_clip` or
single-concrete-clip `audio_track` descriptor only after the product layer has
verified the complete immutable source -> `vme.beats` map -> processing receipt
CAS chain. Exact analyzed events are placed from source time onto the project
timeline and compiled into bounded envelopes; the compiler never reads a map,
accepts a path, estimates a BPM, or substitutes a silent zero response.
Positional media inputs remain separate from deduplicated dependency lineage,
and the map/receipt identities participate in replay, plan hashing, output
parents, and the render receipt. Validation is repeated immediately before
native execution.

`club_strobe`, generated/mix sources, zero- or multi-clip `audio_track`
selectors, remaining effect/background targets, patterned or animated
backgrounds, unsupported donor effects/keyframes, subtitle sidecars not
imported as text clips, GPU acceleration, and perceptual review remain explicit
gates and fail closed. The generic `media.finish` authority remains separate;
the production composition no longer aliases it as `vme.render`.
