# Shared CPU-first finished-media operations

This is the operational contract for the shared native media slice in pre-UI
Area 5. Read ADR 0034 and Sections 26 and 28 of
`docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md` before changing the surface.

## Separate product services, one native substrate

`media.finish` is the generic single-artifact finishing capability.
`vme.render` is the persisted-project/timeline render capability. They share
the same H2-governed contained native-process runner, CAS authority, operation
projection, and authenticated port 10190, but they do not pretend to have the
same request semantics. The production composition disables the former
compatibility alias that mapped `vme.render` to `media.finish`.

Finished-media actions are `capabilities`, `analyze`, `submit`, `status`,
`events`, `cancel`, and `recover`; VME uses the equivalent `operation` lookup
name for its project-render document. Event history uses the common normalized
operation projection.
The service presently executes synchronously inside the submit request while
persisting every stage, so another client can read or cancel the live durable
operation. A later queue worker may consume the same document contract; it may
not create a second scheduler or artifact authority.

## Security boundary

The plan schema contains only reviewed modes, codecs, containers, bounded
numbers, and immutable artifact IDs. The compiler owns every native argument.
Caller-controlled paths, arbitrary filters, commands, shell parsing, and
environment injection are prohibited.

Input blobs are verified in the AR CAS before use. Temporary output lives only
under the artifact authority's managed temporary root, uses a random exclusive
name, and is removed after publication or terminal failure. The input is never
modified.

## Lifecycle and evidence

1. Analyze performs structural validation and reports blockers without
   starting a process.
2. Submit persists plan hash, owner, idempotency identity, lifecycle, and
   requested resources.
3. Input probe, transcode, and output probe each receive exact H2 attribution
   and native containment.
4. The output is technically checked and published to the CAS.
5. A processing-manifest artifact records plan, parents, normalized probes,
   binary/command/log hashes, resource lease/fence evidence, output identity,
   sync warning, and the distinction between technical and perceptual review.
6. Every native lease is released after exact process cleanup. The operation
   points to both immutable artifacts.

Progress is stage-level known progress, not fabricated frame-level precision.
Process failure, timeout, log limit, cancellation, missing output, and failed
probe are different terminal evidence. A restart-visible nonterminal record is
not replayed automatically; explicit recovery starts a new attempt.

## Current qualification boundary

Real CPU-only tests generated and retrieved WAV and MP4 outputs, verified
audio/video streams and dimensions, read the processing manifest, exercised
idempotent replay and explicit interrupted-operation recovery, and observed
zero active H2 leases afterward. No model or GPU was used.

This is `qualified_with_limits`. Full native composition, two-pass mastering,
stabilization, larger codec/container fixtures, remote raw bytes, perceptual
review, Linux wheel relocation, and portable-rootfs qualification remain
separate evidence gates.
