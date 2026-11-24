# Agent Rocko H3 recursive supervisor and schedule report

Date: 2026-08-28

Status: source and isolated-wheel qualification passed

## Outcome

The two locally executable H3 runtime gaps are closed in current AR source:

- one bounded concurrent supervisor now drives the existing durable operation
  graph through the existing dependency-ready H2 scheduler and resource
  broker; and
- one bounded crash-safe dispatcher now drives the schedules already owned by
  the durable agent graph.

No competing queue, scheduler, operation database, lifecycle manager, Python,
venv, or port was created. TQ remains a behavior donor; none of its source or
installed distro was modified.

## Recursive supervisor behavior

The new supervisor requires an explicit executor for every exact workload ID.
It admits only dependency-ready work, runs independent admissions concurrently,
persists `running` before the external effect, records declared acceptance
evidence, passes through verification and review, releases the exact H2 lease,
propagates dependency failures, and terminalizes the operation.

It has no autonomous retry loop. Reconstructed running/cancel-requested work
or partial post-effect evidence is reported indeterminate and not executed
again. Fully persisted verification/review evidence can continue without
repeating the effect. An exact terminal H2 lease left by a crash is released
only if the broker proves no process/activity cleanup remains. Passes,
admissions, and concurrency are explicitly bounded.

## Schedule behavior

Schedule advance and `schedule_dispatch.prepared` are committed atomically in
one hash-linked event-store command. Once and interval semantics remain in the
existing agent graph. Handlers are exact schedule-ID registrations. Missing
handlers do not advance the schedule.

A per-occurrence cross-process lease spans claim through the terminal handler
receipt. Concurrent recovery therefore cannot classify a live handler as a
crash. A true prepared-without-terminal restart is marked indeterminate and is
never automatically replayed. Handler success stores only SHA-256 evidence and
an optional operation identity; failure stores a bounded type code.

## Evidence

- Focused H1/H2/H3/packaging gate: **106 passed, 2 skipped** in 11.38 seconds.
- Complete source gate: **1,556 passed, 6 skipped, 399 subtests passed** in
  157.06 seconds.
- Ruff: clean over `src`, `tests`, `agent_rocko`, and `packaging`.
- Python compilation: passed for `src` and `packaging`.
- Active JSON parse: passed.
- Fresh isolated no-venv wheel: 812,012 bytes, SHA-256
  `8FBC11392C41FF780698D3B887489572A4C607779177129D24ABF96E9F93AC64`.
- Comprehensive correlated log paths: passed in both new runtime tests.

Detailed authority and qualification records are ADR 0027 and
`docs/qualification/2026-08-28-h3-recursive-supervisor-schedule-dispatch.json`.

## Honest completion boundary

This materially closes the general source-level recursive supervisor and
wall-clock schedule-driver gaps. It does not manufacture the remaining
external evidence:

- no credential-backed Grok or cross-provider recursive journey ran;
- no GPU/local-model or mixed-engine load ran because those devices remain out
  of scope and occupied;
- no neutral Hermes/pi/Prime common-task benchmark ran;
- no semantic-memory or live learned-policy promotion/automatic rollback was
  demonstrated;
- no integrated TTS, Omni/ComfyUI, VME, or optional inference-engine journey
  was added;
- no unified visual UI work began; and
- the stable Windows guardian bootstrap update remains separately qualified
  future work.

The newest source is ahead of the last qualified portable generation
`AgentRocko-0.1.0-20260828-153013`. The wheel contains this slice, but the
visible rootfs does not and is not relabeled. A later deliberate portable
rebuild and relocation gate must close that installed boundary.
