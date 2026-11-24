# Agent Rocko mentor assessment and build plan

Date: 2026-08-14

## Review status

The Agent Rocko planning set has been reviewed in full, including the main
3,397-line design document and the appendices and machine catalogs covering 59
TQ profiles and 674 TQ test files. This was a read-only design review. No source
code or runtime state was changed.

The reviewer has the necessary TQ Server harness context to act as TQ's
technical mentor and acceptance judge while TQ builds Agent Rocko.

## Implementation update

The initial review described above remains the historical basis for this plan,
but Agent Rocko now has executable foundation code. As of 2026-08-22 the
repository includes:

- The versioned identity, discovery, supervision, resource, operation,
  verification, receipt, review, checkpoint, and bounded single-assignment
  foundations already covered by the repository suite.
- A generation-aware client connection contract with complete snapshots,
  monotonic cursors, explicit stale-state removal, bounded replay, and
  deterministic resynchronization.
- A typed bounded control workspace with immutable JSON values, artifact
  references, optimistic revisions, checkpoint serialization, and bounded
  prompt projection.
- Durable retained-agent handles and typed mailboxes with deadlines, resource
  lease references, visibility labels, checkpoint references, ordered delivery,
  acknowledgement, cancellation, expiry, backpressure, and terminal-only queue
  release.
- An immutable candidate-delta qualification authority for prompt supplements,
  routing policies, skills, memory policies, and subagent specifications. It
  requires content hashes, provenance, replay evidence, independent review,
  versioned activation, disablement, supersession, and exact rollback targets.
- A restartable repository-work composition that uses the existing work path
  as its only lifecycle authority while atomically checkpointing its bounded
  control workspace, retained worker and mailbox, artifact references, and
  complete generation-aware client projection. It proves inspection, bounded
  delegation, worker recovery/resume, verification, independent review,
  receipted completion, and stale-state-safe reconstruction.
- A local-first shared-ingress composition with one stable loopback address,
  collision-safe backend lease ownership, endpoint-free capability discovery,
  deterministic replica routing, bounded atomic registry persistence, and
  conservative restart reconciliation that requires fresh readiness before a
  restored backend becomes routable.
- First bounded application-adapter slices that route TTS discovery, device
  capacity, schema, dry-run, resource-admission, and cancellation requests
  through shared ingress to an exact instance; preserve TTS-owned request and
  response validation; keep routing, transport, and response failures distinct;
  block restored routes pending fresh readiness; and perform no service launch.
  Exact synthesis submission and exact job-status reads already exist. The
  foundation owns an immutable `TtsJobLifecycleHandle` that pins one exact TTS
  job instance with `build_id`, `instance_id`, `capability_id`, `model`,
  `job_id`, and the exact `registration` resolved at submission time. Status
  advancement and lifecycle-bound cancellation each re-resolve that pinned
  registration through shared ingress. Cancellation forwards the raw `job_id`
  to the existing exact-instance cancellation adapter and makes exactly one
  explicit transport call; routing or registration mismatch makes none, with no
  model-wide fallback. This boundary keeps sibling instances isolated and
  excludes polling, retries, service/UI work, streaming, publication, and
  broader workflow orchestration.

  The durable TTS lifecycle checkpoint slice is complete. The versioned
  lifecycle-handle codec deterministically preserves the exact build, instance,
  capability, model, job, and resolved registration identity with strict
  decoding and mismatch rejection. `TtsJobLifecycleCheckpointStore` provides
  bounded atomic persistence and load/restore operations for one handle, with
  optional bounded artifact intent. Restore first validates the stored bytes,
  then re-resolves the pinned exact instance through shared ingress and accepts
  it only when the ready registration exactly matches the stored registration.
  Malformed, oversized, unreadable, missing, ambiguous, expired, invalid,
  not-ready, or replacement routes fail closed; the boundary performs no TTS
  transport operation. It records durable validated checkpoint state only and
  does not add UI, service launch, automatic continuation, or job authority.

  The lifecycle also exposes one immutable, caller-bounded artifact retrieval
  outcome and composition API. Shared ingress is the sole routing authority for
  the retrieval: its single resolution both re-resolves the pinned exact
  instance and gates the one artifact-byte read. Typed metadata and bytes are
  preserved, while routing/readiness, transport, and response outcomes remain
  distinct. Focused deterministic tests cover every pre-transport zero-call
  failure and every downstream exactly-one-call outcome.

  The bounded synchronous workflow entry `run_tts_artifact_workflow` eagerly
  validates all caller bounds—`artifact_id`, `max_bytes`, `timeout`, and
  `polling_interval`—before `start()` can submit a job. Invalid bounds short-
  circuit with a deterministic typed failure that touches no stage boundary.
  The workflow composes a typed start-wait-single-artifact sequence while
  retaining shared ingress as the routing authority and the pinned
  `TtsJobLifecycleHandle` as the lifecycle authority. This preserves the proven
  lifecycle artifact boundary and does not attribute the workflow-entry defect
  to `get_tts_job_artifact`. Documented exclusions remain UI, persistence,
  streaming, retries, implicit cancellation, detached or broader orchestration,
  service launch, publication, and bulk transfer.

The user was notified before the first served UI slice began. That bounded
loopback projection now consumes the production repository connection snapshot
and ordered connection events without becoming a second workflow authority.
It reconstructs from the real checkpoint boundary, keeps client-only events
out of durable workflow state, and is tested with production contracts rather
than mutable fakes. A larger native product shell remains a later UI phase.

The backend portion of shared ingress and discovery is also proven. Socket
binding, proxy transports, authentication, TLS, quotas, and remote publication
remain later adapters rather than hidden responsibilities of the registry.
The first TTS compositions now prove that existing read-only, dry-run,
resource-admission, and cancellation adapters can use shared ingress without
duplicating lifecycle or capability authority. Exact-instance, caller-bounded
artifact-byte retrieval is implemented for single-artifact transfers after
  exact instance resolution; streaming, broader synthesis workflow, mutation,
  persistence beyond the completed lifecycle checkpoint boundary, and
  large/chunked/ZIP transfer remain separate bounded slices. The public
  root-importable TTS operation-bridge execution guard retains its durable
  command recovery barrier and restores a completed result without replay.
Service launch remains absent.

## Overall judgment

Agent Rocko's architecture is exceptionally ambitious and fundamentally sound.

| Area | Rating |
| --- | ---: |
| Product vision | 10/10 |
| Architecture concepts | 9/10 |
| Existing suite foundation | 8.5/10 |
| Current executable build plan | 6.5/10 |

The executable-plan rating is lower because the documents combine three
different horizons:

1. The first usable Agent Rocko.
2. The mature single-machine product.
3. The future multi-node, multi-orchestrator platform.

Trying to build all three simultaneously would recreate the slow, sprawling
behavior that TQ has been working to eliminate.

## Recommended architecture decisions

- Build a new product from the working contracts, not by combining four
  repositories mechanically.
- Use one Agent Rocko-owned canonical Python installed into directly, with no
  venv by default. Share compatible dependencies across migrated capabilities.
- Treat donor processes, environments, and VHDXs as migration evidence rather
  than the installed endpoint.
- Permit a narrow immutable compatibility environment only after a dependency
  incompatibility is reproduced, documented, and bounded.
- Assemble one Agent Rocko Linux distro after the dependency baseline and
  migration slices have been qualified.
- Adopt VME's schema-v2 discovery and relative token-file design.
- Establish stable identities, receipts, events, discovery, and resource leases
  before building advanced orchestration.
- Establish one generation-aware client/runtime connection and event contract
  before building the native UI. CLI, UI, API, Canvas, automation, and detached
  clients must observe the same authoritative execution state.
- Provide a persistent typed control workspace for context-efficient work, but
  keep authority, provider calls, credentials, resource admission, and durable
  state transitions in the host control plane.
- Treat current source and current tests as authoritative. The reports are
  migration evidence and may drift.
- Keep the user-facing product unified while preserving appropriate internal
  process boundaries.

## Immediate TQ preparation

Before TQ starts the large Rocko build, correct the foundations that could
jeopardize a long operation:

1. Replace TQ's unsafe compaction fallbacks. It must never silently delete the
   middle of context or truncate original user instructions.
2. Enforce short, bounded worker assignments and deadlines. Do not permit
   1,200-second orientation turns.
3. Reuse one bounded workspace map so helpers do not repeatedly rediscover
   large trees.
4. Record the actual model, reasoning, route, tools, skills, context, timing,
   and observed effects in every receipt.
5. Strengthen interactive resource protection across CPU, RAM, GPU, processes,
   I/O, and provider admission.
6. Qualify learning before trusting learned skills during the build. Current
   admission machinery is stronger than the evidence for learned-skill quality.
7. Create a migration/change ledger so every relevant TQ improvement is
   classified and carried into Rocko.

## Prime Agent-derived near-term requirements

The 2026-08-22 review of
[Prime Agent](https://github.com/PrimeIntellect-ai/prime-agent) reinforces four
near-term Rocko requirements. These are native Rocko capabilities, not a plan
to embed Prime Agent as a dependency.

1. Build generation-aware snapshots, monotonic event cursors, bounded replay,
   and deterministic stale-state removal into the client/runtime boundary.
2. Add a checkpointable typed control workspace so agents can retain working
   data and task handles outside prompt context. Offer programmable composition
   to capable models and simpler typed tools to auxiliary models.
3. Give retained workers and sub-orchestrators durable handles and typed
   mailboxes with cancellation, deadlines, resource leases, visibility scopes,
   evidence, and recovery.
4. Treat self-improvement as a candidate-delta pipeline: immutable core rules,
   provenance, replay evaluation, independent review, versioning, disablement,
   and rollback.

Executable skills should use progressive disclosure and typed callable
contracts, but dependencies must be immutable and isolated when incompatible.
One versioned semantic command/event model should serve UI, CLI, API, Canvas,
and automation even when their transports differ.

## Recommended build sequence

### 1. Bootstrap the Agent Rocko repository

Add repository guidance, preservation boundaries, architecture decisions,
generated navigation, tests, and a clean source layout.

### 2. Build the contract spine

Define stable identities and schemas for services, builds, capsules, sessions,
operations, jobs, artifacts, endpoints, model placements, project revisions,
events, receipts, errors, and leases.

### 3. Build deterministic supervision

Add the Windows guardian, exact-process supervision, readiness checks,
immutable candidate versions, rollback, safe restart, and recovery handoffs.

### 4. Build resource authority

Add bounded CPU/RAM/GPU/process/I/O accounting, atomic reservations, leases,
protected interactive capacity, cleanup attribution, and honest resource
telemetry.

### 5. Port the TQ harness core

Preserve ordinary chat versus durable operations,
orchestrator/worker/verifier/reviewer separation, exact ownership, evidence
invalidation, steering, cancellation, recovery, and completion authority. Add
the generation-aware connection boundary, typed persistent control workspace,
retained-agent handles, and typed mailboxes here so later surfaces do not invent
separate execution paths.

### 6. Prove one vertical slice

Prove this complete path:

```text
Master Rocko chat
    -> repository inspection
    -> bounded delegated work
    -> verification
    -> independent review
    -> artifact and receipt
    -> UI display
    -> restart and continuation
```

### 7. Add shared ingress and discovery

Provide one stable Rocko address while keeping internal services independently
managed.

### 8. Integrate existing applications through adapters

Bring in Omni, TTS, and VME one capability slice at a time. Requalify every
migrated behavior.

### 9. Build the unified UI

Build chat first with progressive disclosure, live work visibility, Canvas,
Media Library, Operations Center, creator workspaces, and detachable VME views.
The user must be notified and shown the proposed UI scope before implementation
begins. The UI consumes authoritative snapshots and events from the shared
connection contract; it does not become a second execution owner.

### 10. Qualify and assemble the Agent Rocko distro

Converge donor dependencies on one AR-owned Python, document any proven narrow
exceptions, then produce and qualify the Linux distro layout, install path,
stable ingress, recovery, and data-preservation behavior.

### 11. Defer the far horizon

Multi-node federation, arbitrary sub-orchestrator graphs, training execution,
large-scale historical federation, and automatic skill promotion come after
the single-machine foundation is dependable.

## Proposed model team

The requested model lineup is appropriate:

- **Sol:** lead orchestrator and integration authority.
- **Terra:** complex implementation and integration work.
- **Luna:** fast bounded coding, tests, documentation, and diagnostics.
- **Codex Spark:** tightly scoped high-throughput edits.
- **Grok:** independent architectural, creative, and adversarial review, plus
  qualified implementation work.
- **DeepSeek:** hosted implementation and review capacity, selected by observed
  quality and latency.

The complete team should not launch automatically. TQ should expose the
dependency-ready frontier and use only the qualified capacity needed.
Independent reviewers should use a different model or provider family where
practical.

## Mentor and student operating rule

TQ performs the construction. The mentor will:

- Approve bounded work packets.
- Watch latency and resource consumption.
- Inspect actual diffs rather than model claims.
- Check exact routing and receipts.
- Run proportionate deterministic tests.
- Inspect the served UI when applicable.
- Stop expanding a task when it ceases to be productive.
- Fix systemic TQ harness problems before allowing them to spread.
- Ensure shared fixes are carried into Agent Rocko.

The strongest first move is not writing the Rocko UI or moving the four
applications. It is preparing TQ's compaction, receipts, timing, and resource
boundaries, then creating Rocko's contract spine and proving one complete
vertical slice.
