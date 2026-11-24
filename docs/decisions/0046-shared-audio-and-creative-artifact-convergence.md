# ADR 0046: shared audio and creative artifact convergence

## Status

Accepted on 2026-08-29 for the non-UI creator integration.

## Decision

The tested TTS audio editor is now an AR-owned strict library in
`src/tts_audio_core` and is exposed as `media.audio` on the existing
application-service registry. It accepts only verified immutable artifact IDs,
supports bounded peaks/dry-run/render/recovery operations and 21 declared
effects, publishes immutable lineage, and never accepts caller paths. Optional
effect dependencies fail explicitly in strict mode.

TTS management now exposes the donor's useful job, project, voice, recovery,
archive, and chunk-media behavior through `tts.manage`. The public service
selects every private route, redacts private paths, requires exact confirmation
for deletion, fences effects with durable idempotency, streams files into the
common CAS, verifies signatures and hashes, and safely reuses identical
content. Donor maintenance that would compete with AR's cache/process
authorities is not exposed.

MiniMax/Omni output, TTS output, the shared audio editor, and VME Audiogen all
publish into the same artifact authority. Focused cross-suite checks insert
Omni and edited-audio artifacts into an AR VME project and run the transferred
render preflight without exposing a filesystem path. Remote clients retain the
same operations through port 10190 while Rocko may invoke the bindings directly
in process.

No UI, model download, model load, GPU use, new public port, second Python, or
venv is introduced by this decision.
