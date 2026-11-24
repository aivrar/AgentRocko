# Agent Rocko H2 global resource scheduler report

Date: 2026-08-27

Status: H2 foundation implemented and CPU-qualified; live engine integration
and final portable qualification remain tracked work

## Outcome

AR now has one durable global resource authority and one dependency-ready
scheduling policy for model, native-build, TTS, creator, verification, and
future recursive-agent work. The implementation is original AR architecture;
it does not copy TQ's overlapping local queues.

The slice implements:

- atomic CPU, RAM, stable GPU/VRAM identity, disk I/O, network I/O, process,
  provider-slot, provider-token, provider-cost, and exclusive-workspace
  reservations;
- durable leases, fencing tokens, configuration hashes, expiry, release,
  integrity verification, and restart recovery;
- exact child PID/start-token and external-activity attribution, with capacity
  retained until cleanup is actually safe;
- protected interactive/recovery reserve and fair dependency-ready scheduling
  with explicit user priority and critical-path estimates;
- revision-bound cooperative preemption that requests cancellation from the
  lower-priority batch owner and never force-kills from the planner;
- a no-shell resource-governed native process runner with bounded output,
  deterministic environment, timeouts, cancellation, process-tree cleanup,
  atomic log commit, hashes, and stale-lease rejection;
- durable provider token/cost quotas and idempotent observed-usage settlement;
- cross-platform CPU/RAM/process/disk/network observation, with VRAM kept
  behind an explicit qualified observer;
- cold/warm concurrency trial contracts and an adaptive controller that may
  lower, but never invent or exceed, a measured safe ceiling;
- model runtime, TTS lifecycle, and strict product bootstrap seams.

No UI work, local model loading, GPU use, new port, second Python, venv,
provider SDK, inference engine, or optional component installation occurred.

## Doctrine applied

**No fancy precarious voodoo code** is enforced here by explicit typed
requests, strict JSON, ordinary dependency injection, exact identities,
transactional state, deterministic ordering, and visible failure reasons.
There is no task-string resource guessing, shell-string execution, reflection
wiring, monkeypatch-dependent production route, unbounded retry loop, or
silent fallback success.

**Speed is King; Quality is God** is enforced by scheduling only the ready
frontier, preserving interactive capacity, safely admitting independent work
concurrently, measuring cold and warm accepted results, and refusing to count
an unverified or stale result as throughput.

## CPU-only qualification

Evidence file:
`docs/qualification/2026-08-27-h2-global-resource-concurrency.json`

- Concurrency levels: 1, 2, 4, 8
- Phases at each level: cold and warm
- Workloads: 256
- Broker events: 512
- Selected qualified concurrency: 2
- Acceptance: all tested levels eligible; overall qualification true
- Closing state: zero leases, process bindings, and activity bindings
- Integrity: passed

The selection is deliberately conservative: it maximizes the worst cold/warm
verified throughput subject to the declared verification and p95 gates, with a
lower-concurrency tie break. The adaptive controller cannot raise above it.

The qualification script initially found two ordinary setup/fixture defects:
the source path was absent from the invocation, then the synthetic RAM request
was too large for the intended test budget. The source path and proportional
trial request were corrected, the run restarted from clean state, and only the
successful exact evidence was accepted. There was no indefinite retry or
fabricated pass.

## Honest completeness boundary

The H2 foundation is rated **85%**. Its architecture, contracts, persistence,
failure semantics, CPU-only evidence, and core production seams are present.
The remaining 15% is integration and environment evidence, not permission to
claim behavior that was not run:

- served TTS and optional-component transactions still need end-to-end broker
  wiring;
- H3 must supply the durable operation graph and owner cancellation delivery;
- H4 must supply final Linux process containment and whole-distro shutdown;
- mixed real TTS/Omni/build/model execution and GPU/VRAM qualification remain
  unrun while the GPUs are occupied;
- provider quality/cost schedules and a neutral competitor benchmark remain
  unqualified;
- the currently promoted portable rootfs predates this source slice.

These gaps do not require replacing the H2 authority. They are the explicit
next integrations that consume it.

## Verification

An earlier expanded integration selection reported `150 passed, 70 subtests
passed` in 19.22 seconds. The final reproducible H2 command named in the golden
behavior document reports `112 passed` in 18.73 seconds. Broad Ruff over
`src`, `tests`, and the qualification script is clean. The post-addition
closing repository-wide suite reported `1283 passed, 5 skipped, 399 subtests
passed` in 104.90 seconds.

## Next dependency

H3 is next: one durable operation graph with explicit dependencies, retained
agent ownership, restart-safe continuation, passivation, and owner-routed
cancellation. It should consume the H2 broker and scheduler rather than create
another resource authority. UI work remains out of scope and requires advance
notice to the user.
