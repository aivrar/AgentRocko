# AR VME artifact-native beat analysis — 2026-08-31

## Result

Agent Rocko now production-binds one high-value audio-derived subset of the
retained Linux VME `bridge_beats.py` donor through the existing unified product
ingress. Authenticated `vme.beats` callers provide one immutable audio artifact
identity and receive a durable, path-free operation whose beat map and
processing receipt are immutable CAS artifacts. No donor module is imported or
executed, and no UI, listener, daemon, private worker, GPU, model, network
request, dependency install, Python runtime, or venv was added.

The separate VME Windows build remains excluded.

## Exact qualified semantic

- source mode: `audio_clip` by immutable `sha256:` artifact identity;
- algorithm: `onset_energy_v1`;
- frequency focus: exactly `full`, `low`, `mid`, or `high`;
- private decoder mapping: `full` adds no filter, `low` adds
  `lowpass=f=220`, `mid` adds `highpass=f=200,lowpass=f=2500`, and `high`
  adds `highpass=f=2500`;
- decoded form: mono little-endian `f32le` at 11,025 Hz;
- maximum requested duration: 1,800 seconds;
- whole-operation wall timeout: 360 seconds, reduced by any earlier caller
  deadline;
- maximum beat count: 20,000;
- analysis backend: `rolling_mapmul_rms_v1`;
- engine version: `onset_energy_streaming_v2-ar2`; and
- output schema: `vme.beat-map/2`.

The energy collector retains the donor's clear half-frame square-sum reuse:
each complete hop is squared once and adjacent hop sums form the overlapping
RMS window. It remains streaming and bounded, checks cancellation throughout,
rejects non-finite or misaligned PCM, and avoids the former overlapping-frame
Python recomputation.

The same analyzer runs after every fixed decoder profile. Callers cannot supply
filter grammar or raw argv. The normalized focus participates in the immutable
plan and request hash, so changing it under the same operation identity fails
closed; the exact selection is retained in the beat-map CAS artifact,
processing receipt, and public result without exposing the private filter.

## Duration decision

`max_duration_seconds` is a hard input ceiling, not a request to silently
truncate the analysis window. AR asks fixed FFmpeg argv to decode 0.25 seconds
past the ceiling and rejects output above the exact sample limit. Exact-limit
audio is accepted; longer audio fails with
`vme.beats.source_duration_exceeded`. The dry-run plan reports
`duration_policy: reject_source_over_limit` and
`analysis_window_truncation: false`.

## Unified authorities

- The existing `ProductArtifactStore` owns source verification, beat-map and
  receipt persistence, references, and parent lineage.
- `DurableJobDocumentStore` plus the product operation directory own exact
  owner-scoped idempotency, state, recovery fences, events, and replay.
- One `CreativeResourceLeaseAuthority` activity owns source hashing, decode,
  analysis, CAS persistence, and cleanup under H2.
- The existing `ResourceGovernedNativeProcessRunner` borrows that same admitted
  receipt for one fixed FFmpeg argv. Internal durable resource and process
  evidence must match the exact lease ID, fencing token, and request SHA-256.
  The mutation-authorizing fencing token is removed from every service
  projection, result, and CAS processing receipt.
- The fixed decoder uses `-n`; it never overwrites a raced temporary output.
- Dry run is manifest-only. Full hashing happens only after exact H2 admission.
- Recovery never trusts a surviving PCM merely because it is regular and
  sample-aligned. It deletes the exact owned regular file and re-decodes; leaf
  links, parent links, and Windows junctions fail closed.
- Startup reconciliation enumerates exact terminal VME beat documents and
  removes only their derived regular PCM files. It does not prefix-scan or
  delete unowned entries, and untrusted links/junctions are left untouched.
- One owned 360-second monotonic deadline spans planning, source verification,
  decode, source recheck, in-process analysis, CAS persistence, and cleanup;
  caller deadlines can only shorten it. Deadline exhaustion is recorded as
  `vme.beats.operation_timed_out`, distinct from requested cancellation.
- `resource-analysis-vme-beats` fences new analyze/recover calls, cancels every
  exact active in-process operation, waits a bounded interval for `_active` to
  empty, and orders before `resource-creative-activities` during whole-product
  shutdown.

Remote responses contain no source path, executable path, log path, temporary
path, raw argv, filter expression, or private listener address.

## Unified API and composition

The application-service catalog declares `POST /api/v1/vme/beats` with the
existing `vme:render` scope, authenticated remote policy, job and streaming
modes, cancellation, idempotency, dry run, and events. The production CLI
constructs the runtime from the shared artifact, H2, native-process, operation,
and log authorities; registers the binding and normalized cancellation adapter;
and includes its shutdown participant. It is served by the existing Agent Rocko
ingress on port 10190. No new port exists.

The generated OpenAPI and API manifest were deterministically regenerated from
the 50-capability catalog and 64-example package. The beat operation schema is
included in the public schema manifest.

## Honest residual

This is not whole-file `bridge_beats.py` parity. The following remain explicit
fail-closed work:

- `audio_track`, generated, and mix source resolution;
- attachment of analyzed maps to `vme.render` reactor compilation;
- remaining effect and background beat targets;
- donor cache, singleflight, global-stat, and cross-module orchestration
  behavior; and
- broader AI/model/provider VME functions.

The exactly-once donor disposition therefore remains `adapted_partial` with
whole-file `production_enabled: false`. The disposition and creative transfer
ledgers now name this bound subset without upgrading unresolved behavior.

## Qualification

Qualification is intentionally static/CPU and effect-free:

- 21 focused VME beat tests cover deterministic donor equivalence, one-square-
  per-hop structure, all four exact focus profiles, private fixed-filter argv,
  focus-bound idempotency/CAS/result evidence, strict settings and bounds, hard
  duration rejection, whole-operation timeout, manifest-only dry run, exact
  internal H2 evidence, fencing-token redaction, CAS lineage, path-free output,
  junction rejection, cancellation, crash-window and terminal-temp restart
  recovery, shutdown, idempotency, ownership, restart events, and identity
  collision;
- the current bounded VME/API/catalog/donor-disposition gate passes 58 tests;
- the base tranche's 55-test CLI/control/resource/import/SQLite overlap gate
  remains recorded separately;
- targeted Ruff checks pass; and
- direct CLI plus legacy API imports pass.

Tests use a fixed fake native runner that returns the exact borrowed admission
receipt. They do not launch FFmpeg or perform sustained CPU, GPU, model,
network, WSL, download, or install work.

## Superseding render-attachment completion

The earlier honest residual above is now partly closed. `vme.render` accepts an
explicit timeline-level map/receipt binding for an `audio_clip`, or for an
`audio_track` containing exactly one concrete audio clip. Persistence retains
both control artifacts. Preflight and execution independently re-verify the
complete current source -> map -> receipt CAS lineage and strict bounded JSON
before exact events reach the pure reactor compiler. Map/receipt identities are
immutable replay/hash/output/receipt dependencies and never positional FFmpeg
inputs.

The compiler places each event from source time onto the project timeline,
honors exact strength, analyzed filters/divisions, source offset and reactor
phase, and retains the existing attack/release and expression bounds. A target
clip may select at most 48 events. Missing, stale, malformed, truncated,
filtered-empty, overbound, or mismatched data fails closed; no zero envelope or
BPM estimate is substituted.

Still unresolved are generated/mix source materialization, zero- or multi-clip
`audio_track` resolution, remaining effect/background targets, and the donor's
broader cache/singleflight/global-stat/cross-module behavior. The donor file
therefore remains honestly `adapted_partial`. Each render stage reuses its own
already-verified source manifest so a large audio artifact is not immediately
hashed twice; analysis and execution still independently verify it, and map/
receipt artifacts still reverify. No persistent cache was added. Capability
metadata separately describes manual-grid clamping/fixed controls and analyzed
0..1 minimum strength/exact response windows. The combined completion gate
passed 220 tests with the intentional real native FFmpeg render deselected, and
targeted Ruff passed. Current generated truth is 50 capabilities across 51
OpenAPI paths, 67 examples, and 115 schemas. No native media process, model,
GPU, network, install, listener, worker, second Python, venv, or UI was used.
