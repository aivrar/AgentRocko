# ADR 0008: Exact-instance TTS adapters through shared ingress

## Status

Approved and implemented as the first bounded application-adapter slices. They
do not launch TTS, add a second service registry, or extend beyond the existing
exact synthesis submission and exact job-status read boundaries.

## Context

The shared ingress can recover and route independently managed loopback
backends, while the existing TTS adapters validate documented discovery,
device-capacity, schema, and dry-run operations. The missing composition was a
safe path between them. A caller that names a TTS instance must never be routed
silently to a sibling replica or stale generation.

## Decision

- Resolve TTS adapter calls against an exact build, instance, and registered
  capability.
- Keep the shared listener authority as the only registration and readiness
  authority; adapters receive the selected endpoint but retain TTS request and
  response semantics.
- Support read-only discovery, device-capacity, general or model-specific
  schema, and exact artifact-metadata operations, plus the existing
  non-synthesizing dry-run and typed cancellation operations. Artifact metadata
  reads return an immutable artifact reference and metadata for one requested
  artifact identifier; they never return or transfer audio bytes. Caller-bounded
  artifact-byte retrieval is implemented and returns the exact artifact bytes for
  a single requested artifact identifier after exact instance resolution; it does
  not stream, chunk, ZIP, or synthesize media. Cancellation accepts an optional
  job identifier and issues POST /api/tts/{model}/cancel only after exact route
  resolution.
- Reject malformed or identity-mismatched dry-run invocations before transport.
- Keep missing, ambiguous, expired, transport, and rejected-response outcomes
  distinct and typed. Native discovery, device, and schema adapter errors are
  not collapsed into routing errors.
- Scope expiry checks to the requested instance so an expired sibling cannot
  misclassify a genuinely missing route.
- After restart, restored listeners remain unroutable until fresh readiness is
  committed for the current generation.
- Keep transports injected for deterministic qualification without launching a
  service, mutating TTS state, or producing media.
- Load the canonical `src` package under one public module name when commands
  run from the repository root. Duplicate `src.agent_rocko` and `agent_rocko`
  class identities are forbidden.
- Own an immutable `TtsJobLifecycleHandle` that pins one exact TTS job instance.
  The handle carries `build_id`, `instance_id`, `capability_id`, `model`,
  `job_id`, and an immutable snapshot of the `registration` resolved at start.
  Start first resolves the requested build, instance, and capability, then
  invokes the existing exact synthesis-submission boundary once. It returns a
  handle only when that boundary returns a job identifier. Status first
  re-resolves the handle's exact identity through the shared authority and
  requires the resulting registration to match the pinned snapshot. Only then
  does it invoke the existing job-status boundary once with the raw `job_id`.
  Route and registration mismatches make no status request; an unsuccessful
  submission or status boundary result is retained as the outcome error. This
  boundary keeps sibling instances isolated and excludes polling, retries,
  persistence, service/UI work, streaming, publication, and broader workflow
  orchestration.
- Serialize the immutable lifecycle handle at checkpoint schema version 1 as
  deterministic compact JSON containing exactly its version, build/instance/
  capability/model/job identity, and resolved registration. Decode strictly:
  reject malformed or duplicate-key JSON, missing or unknown fields,
  unsupported versions, invalid values, and any handle/registration identity
  mismatch. A restored handle retains the exact instance boundary.
- Keep this codec storage-agnostic. It provides no persistence, UI, automatic
  restart, or automatic continuation orchestration.
- Persist restart-stable artifact intent with every new lifecycle checkpoint:
  the checkpoint records the immutable lifecycle handle together with the
  requested `artifact_id` and positive `max_bytes` bound. Legacy handle-only
  checkpoints remain valid and are interpreted using the restart request's
  artifact intent; they are not eagerly migrated or rewritten merely because
  they are read.
- Before continuation, dispatch compares persisted artifact intent with the
  requested `artifact_id` and `max_bytes`. A mismatch is an invalid outcome
  before any status or artifact transport, and the restart path never
  resubmits the job. A matching checkpoint continues the pinned exact-instance
  handle under the persisted byte bound.
- This artifact-intent guard does not alter checkpoint retirement, crash-safe
  delivery recovery, exact-instance routing, or caller-provided byte bounds;
  those contracts retain their existing behavior.
- Compose one durable restart/fresh-dispatch choice through the frozen
  `SharedIngressTtsRestartRequest`. The composition boundary accepts the
  existing shared ingress gateway and injected transports/dependencies, rejects
  any non-exact request type, non-positive checkpoint or artifact byte bound,
  or unpaired artifact/receipt path before delegation, and otherwise calls
  `dispatch_tts_restart` exactly once with values unchanged. It adds no
  registration/readiness authority or restart, polling, routing, retrieval,
  recovery, delivery, retirement, or transport behavior.

## Rejected alternatives

- Select any TTS replica while ignoring exact instance identity.
- Trust persisted readiness after restart.
- Reimplement TTS payload or response validation in the shared ingress.
- Use an artifact-metadata read as an artifact-transfer or audio-byte download
  path.
- Collapse HTTP errors, malformed responses, and transport failures into one
  misleading outcome.
- Import the source package under two names and rely on ad hoc class aliases.
- Launch TTS or synthesize media as part of foundation tests.
- Treat all artifact transfer as deferred when exact-instance retrieval is
  implemented.
- Fall back to model-wide cancellation when the handle's exact registration no
  longer resolves.

## Resource admission

Resource admission is implemented at the composition boundary: after exact
TTS route success, `admit_tts_reservation` delegates to the shared resource
authority and returns the admitted or rejected resource state. Route failures
leave the supplied resource state unchanged.

## Deferred work

Streaming, broader synthesis workflow, mutation, persistence, service/UI work,
automatic restart/continuation, publication, and large/chunked/ZIP transfer
routes remain later bounded slices;
they must reuse the same registration authority and preserve TTS ownership.
Service launch remains absent.

## Verification

Passing focused and full pytest receipts cover the current lifecycle start and
status path. The focused receipt covers an immutable registration snapshot,
exact start resolution and one submission call, exact status re-resolution and
one raw-job-id status call, and no status call on route or registration
mismatch. The full receipt is the authoritative regression receipt; no broader
claim is made here beyond those passing receipts.
