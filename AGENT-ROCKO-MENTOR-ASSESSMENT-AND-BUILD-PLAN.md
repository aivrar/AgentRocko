# Agent Rocko mentor assessment and build plan

Date: 2026-08-14

## Review status

The Agent Rocko planning set has been reviewed in full, including the main
3,397-line design document and the appendices and machine catalogs covering 59
TQ profiles and 674 TQ test files. This was a read-only design review. No source
code or runtime state was changed.

The reviewer has the necessary TQ Server harness context to act as TQ's
technical mentor and acceptance judge while TQ builds Agent Rocko.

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
- Initially retain the existing application processes, environments, and VHDXs
  behind typed adapters.
- Do not force one Python, Torch, virtual environment, or process.
- Standardize the control plane on one preferred Python, with immutable
  exception runtimes for incompatible engines.
- Do not collapse into one VHDX during the first build. Make that a later,
  qualified migration.
- Adopt VME's schema-v2 discovery and relative token-file design.
- Establish stable identities, receipts, events, discovery, and resource leases
  before building advanced orchestration.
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
invalidation, steering, cancellation, recovery, and completion authority.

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

### 10. Consolidate packaging later

Move toward one Rocko VHDX only after the adapters, paths, ports, environments,
recovery, and data preservation have been proven.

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
