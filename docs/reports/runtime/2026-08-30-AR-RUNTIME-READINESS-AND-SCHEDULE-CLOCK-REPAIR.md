# Agent Rocko readiness and schedule-clock foundation repair

Date: 2026-08-30

Scope: non-UI foundation closure for two findings in
`docs/reports/audits/2026-08-30-AR-SWEEPING-FOUNDATION-FUNCTION-TRUTH-AUDIT.md`.

## Readiness truth

`src/agent_rocko/application_readiness.py` now provides a read-only projection
over a frozen `ApplicationServiceRegistry`.

It keeps two independent truths:

- core listener state and whether that listener accepts requests;
- application-capability completeness, with exact total, available, degraded,
  unavailable, request-accepting, non-request-accepting, degraded/accepting,
  degraded/non-accepting, and `not_installed` counts.

The product can therefore remain live and ready while optional components are
truthfully absent. Optional absence makes capability completeness partial; it
does not fabricate a whole-product liveness failure.

The projection calls only the frozen registry's bounded status catalog. It
does not invoke `system.health` or any other application-service handler, so a
health handler can use the projection without recursive health execution.

## Autonomous durable schedule clock

`src/agent_rocko/schedule_dispatch_service.py` now provides an opt-in
`BoundedScheduleDispatchService`.

The service owns exactly one daemon clock thread and performs non-overlapping
passes. Each pass calls the existing orchestrator
`dispatch_due_schedules(observed_at_ns=..., max_dispatches=...)` entry point.
The configured dispatch bound cannot exceed the existing durable dispatcher's
32-occurrence per-pass maximum.

The clock does not:

- create or update schedules;
- inspect or guess mailbox ownership;
- recreate schedule handlers;
- add another orchestration or persistence authority.

Failures are contained per pass, recorded in the comprehensive operation log,
and retried with bounded exponential backoff. The service exposes content-free
state counters, explicit idempotent start, bounded stop/join behavior, and a
`ScheduleDispatchShutdownParticipant` for whole-distro shutdown. A dispatch
callback that fails to return the bounded result contract is treated as a
failed pass rather than accepted as success.

Construction itself still starts no thread. Production now creates the service
from the CEO fabric's sole durable dispatch authority, then starts it only after
the frozen application-service registry has been composed and capability
reconciliation has completed.

The shutdown participant ID is deliberately ordered before browser, creative,
model, private-worker, and resource finalizers. A join timeout raises an
incomplete-shutdown failure instead of returning `clean: false` inside an
otherwise clean distro receipt, so the shutdown can be retried without falsely
claiming that the autonomous clock is gone.

## Production health composition

`system.health` now calls the readiness projection over the actual frozen
production registry. Top-level `status` describes the shared listener, while
`capability_completeness` carries exact partial/complete truth. The result also
reports bounded subsystem state for the schedule clock and generic Omni worker
manager. Optional engines can therefore be absent without lying either that the
listener is down or that the whole capability surface is complete.

## Verification

The new tests cover:

- listener-ready plus optional-`not_installed` truth;
- exact degraded/non-accepting counts;
- frozen-registry enforcement;
- proof that readiness never invokes the health handler;
- opt-in and single-thread/non-overlap behavior;
- exact dispatch keyword/bound propagation;
- failure logging and observable backoff;
- invalid clock containment;
- oversized-result rejection;
- bounded shutdown timeout and clean later retirement.

Latest focused production-composition result:

```text
56 passed in 4.54s
```

The run included CLI production composition, Omni management, readiness,
schedule dispatch, application-service behavior, and shutdown-adjacent tests.
Ruff and Python compilation passed for the changed production modules.
