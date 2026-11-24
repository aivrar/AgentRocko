# ADR 0027: Bounded recursive supervision and crash-safe schedule dispatch

Date: 2026-08-28

Status: accepted and qualified in source and isolated wheel; portable rebuild
deferred

## Context

ADR 0019 established durable capsule, operation, goal, and schedule state. ADR
0018 already owns global dependency-ready scheduling and all resource leases.
The remaining H3 execution gap was not another graph or scheduler: AR needed a
bounded runtime that could drive the existing operation graph, plus a safe
wall-clock pass that could dispatch the schedules already owned by the agent
graph.

Copying TQ's overlapping managers would create competing lifecycle and queue
authorities. Automatically rerunning a workload or timer after an ambiguous
crash would be worse: model, web, creator, or publication effects can be
non-idempotent. The user also requires comprehensive logging, no precarious
voodoo code, maximum useful concurrency, and explicit stopping conditions.

## Decision

### Recursive operation supervision

`RecursiveOperationSupervisor` accepts one existing
`DurableOperationGraphAuthority`, the exact broker already bound to it, and an
executor mapping whose keys must exactly equal the operation's workload IDs.
It does not infer executors from task text, create a queue, or own another
operation state machine.

Each bounded pass:

1. reconciles only safe post-commit H2 lease releases;
2. resumes verification/review only when every declared acceptance result was
   already persisted;
3. propagates dependency failures through the existing operation authority;
4. admits the dependency-ready frontier through the existing H2 scheduler;
5. transitions each admitted workload to durable `running` before invoking
   any executor;
6. runs independent ready workloads concurrently under a maximum of sixteen
   workers;
7. serializes exact verification, acceptance, review, terminal state, and H2
   release through the canonical authorities; and
8. stops at completion, failure, pause, backpressure, ambiguity, cleanup
   failure, or the explicit pass bound.

`running` is the pre-effect crash barrier. A reconstructed `running` or
`cancel_requested` workload is indeterminate and is never automatically
dispatched again. A partially persisted acceptance set is also indeterminate.
A complete acceptance set in `verifying` or `reviewing` is safe to finish
without repeating the executor. A terminal workload whose exact H2 lease was
not released before a crash may finish that release only after the broker
confirms there is no active process or external activity.

Executor exceptions and invalid results become bounded typed failures without
persisting arbitrary exception text. Success requires an exact result for
every declared acceptance check. H2 continues to reject release while an
executor leaves a process or external activity active.

### Durable schedule dispatch

`DurableAgentGraphAuthority.claim_schedule_dispatch` atomically appends the
existing `agent_graph.schedule_advanced` event and one
`schedule_dispatch.prepared` effect barrier in the same SQLite command. A once
schedule is disabled, or an interval schedule is advanced past the observed
time, in the same durable claim that records the pending effect. There is no
lost interval between advancing the timer and recording the effect.

`DurableScheduleDispatcher` performs a bounded pass of at most 32 occurrences.
Handlers are mapped by exact schedule ID. A missing handler leaves the
schedule due and unchanged. Successful handlers return content-free SHA-256
evidence and an optional durable operation ID; exceptions produce a terminal
failure code. A prepared occurrence without a terminal event after process
restart becomes `indeterminate` and is not rerun.

An OS-released per-occurrence execution lease spans claim through handler and
terminal receipt. This prevents a concurrent recovery pass from mistaking a
still-live handler for a crashed process. The lease is only cross-process
exclusion; all schedule state and evidence remain in the canonical agent-graph
event stream.

### Logging and product boundary

Both runtimes emit bounded secret-safe correlated start, success, failure,
ambiguity, and terminal summaries through `OperationDebugLog`. Canonical
state and receipts remain in the hash-linked harness event store. Logging does
not become workflow authority and a log-write failure cannot manufacture
success.

This slice adds no model adapter, provider credential, browser, computer,
creator backend, UI, port, Python, venv, or scheduler. Exact workload handlers
remain responsible for using the already-qualified H1 role/skill/provider and
mediated-tool paths appropriate to their workload.

## Qualification

The focused H1/H2/H3/packaging gate passed 106 tests with two expected
platform skips in 11.38 seconds. It proves concurrent ready-frontier work,
dependency ordering and failure propagation, exact executor mapping, explicit
pass bounds, crash ambiguity, complete-evidence continuation, post-terminal
H2 release recovery, atomic schedule claims, interval catch-up, terminal
handler failure, bounded schedule passes, missing-handler refusal, exact claim
idempotence, live-handler/recovery exclusion, and tell-all log projection.

The final repository source suite passed 1,556 tests with six expected skips
and 399 subtests in 157.06 seconds. Ruff is clean across `src`, `tests`,
`agent_rocko`, and `packaging`; Python compilation and all active JSON parsing
pass.

Fresh wheel
`build/wheel-h3-supervisor-20260828-175646/agent_rocko-0.1.0-py3-none-any.whl`
is 812,012 bytes with SHA-256
`8FBC11392C41FF780698D3B887489572A4C607779177129D24ABF96E9F93AC64`.
It passed a plain isolated `--target` install with no venv, no source import
leak, all required package data, and the four new public runtime exports.
Canonical evidence is
`docs/qualification/2026-08-28-h3-recursive-supervisor-schedule-dispatch.json`.

No UI, GPU, local model, provider credential, network provider, public
listener, second Python, venv, donor mutation, or second scheduler was used.

## Consequences

AR can now drive ordinary dependency-ready recursive operation DAGs and due
schedules through one bounded, durable, resource-governed runtime. The source
gap for general recursive supervision and wall-clock schedule dispatch is
closed without duplicating the H2 scheduler or H3 state owners.

This is not a claim of a fully autonomous model-backed product journey. Real
handlers still need representative Codex/Grok/provider and later local-model
operations, repair/stagnation policy, semantic memory and learned-policy
consumption, donor creator operations, neutral competitor benchmarks, and UI
projection. The latest qualified portable rootfs predates this slice; a later
deliberate rebuild must install and relocate it before the runtime is described
as shipped in generation `AgentRocko-0.1.0-20260828-153013`.

## Amendment 2026-10-30: provider ceilings no longer set the worker count

Provider slots used to default to one or two, which held a recursive tree to
that many running workers on one provider whatever its worker limit said.
Providers now default to `DEFAULT_PROVIDER_SLOTS`, so the worker limit, each
route's capacity and the host budget set the real number. A worker that finds
its route full waits in that route's line. See the 2026-10-30 amendment to
ADR 0018, which quotes the owner's direction.
