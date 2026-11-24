# Agent Rocko H3 durable recursive harness report

Date: 2026-08-28

Status: H3 foundation implemented and CPU-qualified; live recursive execution,
Linux containment, and large-scale evidence remain tracked work

## Outcome

AR now has one durable recursive-agent, operation, context, implementation,
history, and headless-control foundation over the canonical H1 event authority
and H2 resource broker. This is AR-owned architecture rather than a copy of
TQ's overlapping managers.

Implemented and qualified:

- explicit master/sub/worker/reviewer/verifier capsules with parent limits,
  lifecycle, isolation metadata, mailboxes, visibility, teams, goals, schedules,
  direct messages, durable updates, and passivation/wake;
- one immutable-artifact-backed operation DAG with dependency-ready H2
  admission, attempt/lease/fencing state, failure propagation, mandatory
  acceptance, pause/resume/cancel, steering, checkpoint binding, and
  UI-independent attach/detach;
- exact two-phase H2 preemption cancellation delivery from capsule mailbox to
  the matching operation workload;
- loss-receipted context compaction that retains exact middle constraints and
  grouped call/result messages, plus immutable commit, verified restore,
  permissioned fork/handoff, and checkpoint-plus-tail projection;
- an incremental implementation/symbol/relation/capability graph with strict
  source bounds, exclusions, CAS records, literal search, and tamper checks;
- a private historical archive with declared content paths, capsule+stream
  authorization, incremental indexing, verified exact recall, generation-bound
  cursors, full rescan verification, and no private-capsule leakage;
- a bounded transport-neutral JSON API and SDK for agent, operation,
  implementation, history, and event access, with no new listener or process;
- published strict product contracts for agent graph, operation graph, context
  checkpoints, implementation graph, historical archive, and headless access.

No UI work, model loading, GPU use, provider credential, second Python, venv,
new public port, engine install, or optional-component build occurred.

## Doctrine applied

**No fancy precarious voodoo code** means this slice uses complete typed
records, explicit event reducers and method dispatch, declared history paths,
ordinary dependency injection, content hashes, compare-and-swap revisions,
bounded iterative paging, and visible failure. It contains no task-string
routing, reflection dispatcher, monkeypatch-dependent production path, runtime
code injection, shell escape hatch, retry maze, silent fallback success, or
unbounded recursive reconstruction.

**Speed is King; Quality is God** means only dependency-ready work is admitted,
independent work may consume H2 capacity concurrently, large histories are
paged and implementation refresh is incremental, while every completion still
requires exact evidence, verification, acceptance, and durable restart checks.

## Integrated qualification

`tests/foundation/test_h3_harness_qualification.py` proves this sequence:

1. Create root and child capsules plus an exact child-to-root content grant.
2. Create and detach a two-stage inspect/review operation DAG.
3. Append a long child history with an adversarial exact constraint in its
   middle, compact it under a byte budget, commit it, and create a handoff.
4. Index the child history; allow the root to recall it and prove an outsider
   sees no hit.
5. Admit the child workload through H2, release its exact fenced lease, satisfy
   its acceptance check, and passivate the child with its checkpoint.
6. Reconstruct fresh event, broker, artifact, capsule, operation, checkpoint,
   and history authorities from disk and compare pre-restart hashes.
7. Restore the exact constraint, verify the entire history projection, wake the
   child, steer and reattach the operation, then finish independent review.
8. Complete the operation only after every acceptance check passes and prove
   zero active lease or process binding remains.

Focused H3 result: **66 passed, 1 skipped in 17.31 seconds**. The skip is an
existing platform-specific test. Broad H3 Ruff is clean.

## Honest completeness boundary

H3 is rated **84%**. The durable authority and restart architecture is present,
but the remaining 16% is meaningful:

- capsules are durable logical authorities, but a live model-backed recursive
  executor/supervisor has not yet run a representative autonomous journey;
- schedules persist and advance deterministically, but no qualified wall-clock
  schedule service drives them yet;
- `isolation_level` is policy metadata until H4 binds it to Linux process/
  cgroup/container containment and whole-distro shutdown;
- history retrieval is explicit lexical FTS with exact receipts, not yet a
  qualified semantic/embedding memory system;
- large lifetime event/graph limits are implemented, but million-event and
  high-fan-out stress evidence is not yet recorded;
- ACP/MCP/remote transports and end-user detach/rejoin workflows remain H6.

The complete planned harness is therefore not 10/10. The maintained rating
file records the updated whole-program estimate and the exact path to improve
it without inflating untested behavior.

## Portable artifact boundary

The promoted portable rootfs predates ADRs 0013 through 0019. H3 exists in the
Windows source tree only until a deliberate later rebuild and relocated Linux
qualification. This report does not claim otherwise.

## Superseding runtime checkpoint: ADR 0027

The first two gaps under the earlier completeness boundary are now closed in
current source and an isolated no-venv wheel. AR owns a bounded concurrent
`RecursiveOperationSupervisor` over the existing H2/H3 authorities and a
crash-safe `DurableScheduleDispatcher` whose schedule advance and prepared
effect barrier are atomic. Running effects and prepared schedule effects are
never replayed after ambiguous restart; complete persisted verification can
continue safely; exact terminal H2 leases are reconciled; and per-occurrence
execution leases prevent false crash recovery while a handler is live.

The superseding focused gate is 106 passed with two expected skips. The broad
gate is 1,556 passed, six expected skips, and 399 subtests. Fresh wheel
`build/wheel-h3-supervisor-20260828-175646/agent_rocko-0.1.0-py3-none-any.whl`
passed isolated target qualification. Read ADR 0027 and
`docs/reports/harness/2026-08-28-AR-H3-RECURSIVE-SUPERVISOR-SCHEDULE-REPORT.md` before treating the
older missing-supervisor/schedule statements as current.

The remaining H3 evidence is model/provider-backed autonomous repair and
stagnation behavior, semantic/large-scale memory, live transport/product UX,
and representative product journeys. The current qualified portable rootfs is
newer than the historical ADR 0019 boundary above, but still predates ADR 0027.
