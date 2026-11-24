# ADR 0018: Global resource broker and dependency-ready scheduling

Date: 2026-08-27

Status: accepted and foundation-qualified

## Context

ADR 0016 and ADR 0017 established one model/event/context/routing path, but
each future engine, builder, TTS job, creator workload, verifier, and recursive
agent could still have admitted its own work independently. Local semaphores
cannot prevent aggregate CPU, RAM, GPU, I/O, process, or provider overcommit.
They also cannot preserve interactive capacity, attribute an external process
to its exact operation, or decide fairly among dependency-ready work.

The user's GPUs are occupied by another build. H2 therefore has to establish
and qualify the hardware-neutral authority without loading a local model or
claiming unobserved GPU performance.

The governing implementation rules are **No fancy precarious voodoo code**
and **Speed is King; Quality is God**. Resource behavior must be explicit,
bounded, deterministic, inspectable, and measured. It must not depend on task
text guesses, opaque adaptive magic, shell strings, hidden global state, or
retry loops that manufacture apparent progress.

## Decision

`GlobalResourceBroker` is the single durable admission authority for product
work. It stores its state in SQLite, serializes competing admissions with
`BEGIN IMMEDIATE`, and admits a complete resource vector atomically. A vector
can reserve CPU millicores, RAM bytes, stable GPU identities and VRAM, disk and
network bandwidth, process slots, provider slots, provider token/cost budgets,
and exclusive workspace identities. Partial admission is impossible.

Every admitted lease binds an operation, owner, admission class, request hash,
budget-configuration hash, fencing token, expiry, and broker revision.
External work then binds either an exact PID plus process start token or an
explicit external activity identity. Expiry cannot return capacity while a
bound process/activity may still be alive. Cleanup, release, and restart
recovery remain durable and integrity checked.

The broker protects interactive/recovery reserve from batch work. Provider
token and cost reservations are checked in the same transaction as machine
resources. Their usage remains consumed after the lease releases and is
settled idempotently against observed provider usage when available. Missing
native-CLI usage leaves the conservative reservation in place rather than
guessing a smaller value.

`GlobalWorkScheduler` evaluates only the dependency-ready frontier. It keeps
protected admission classes ahead of batch work, honors explicit user
priority, round-robins equal-priority operations, and uses an iterative
critical-path estimate to prefer work that unlocks more remaining duration.
It does not recursively walk an unbounded graph or infer dependencies from
task strings.

`GlobalResourcePreemptionPlanner` can select the minimum deterministic prefix
of lower-priority, explicitly preemptible batch leases needed for a blocked
higher-priority request. The plan is bound to broker revision, victim receipt
hashes, and fencing tokens. Dispatch asks the owning operation to cancel; the
planner never force-kills a process and never sacrifices work to bypass a
provider quota.

`SystemResourceObserver` converts qualified common OS counters into bounded
resource observations. GPU/VRAM observation is an explicit injected boundary
and is disabled when no qualified observer is supplied. Counter reset or
inconsistent samples fail closed.

`ResourceConcurrencyTrial` and `AdaptiveResourceConcurrencyController` make
concurrency evidence-driven. A recommendation requires both cold and warm
trials, verified-result rate, and latency gates. The controller may lower a
qualified ceiling under pressure or degradation; it cannot raise beyond that
ceiling from a transient observation.

## Production integrations in this slice

- Model/provider calls reserve global resources before dispatch. Native CLI
  calls bind the exact child process; remote/provider calls bind an external
  activity. A response arriving after its lease expires is rejected.
- `ResourceGovernedNativeProcessRunner` provides one bounded, no-shell native
  process path with explicit argv, minimal allowlisted environment, exact
  process-tree cleanup, byte-limited logs, hashes, timeout/cancel behavior, and
  a strict result contract.
- The TTS job lifecycle has a global-resource seam that retains its lease
  through waiting, execution, verification, review, artifact delivery, and
  terminal cleanup.
- `GlobalResourceConfiguration` is the one strict bootstrap authority for
  budgets, phase requests, provider quotas, and provider prices.

These are backend foundations. No UI, public port, second Python, venv,
provider SDK, model download, or inference-engine installation was added.

## Rejected alternatives

- Give every subsystem an unrelated semaphore or resource pool.
- Admit CPU, RAM, GPU, process, I/O, or provider capacity in separate steps.
- Identify a live process by PID without its process start token.
- Release capacity at TTL while an attributed external process/activity may
  still be alive.
- Estimate priority, dependencies, resource demand, or preemptibility from
  natural-language task text.
- Let an adaptive controller exceed its measured qualified concurrency.
- Force-kill preemption victims from the scheduler instead of routing durable
  cancellation through their owner.
- Hide output truncation, quota overage, missing usage, counter reset, stale
  result, or cleanup ambiguity behind a success fallback.

## Qualification evidence

The CPU-only qualification at
`docs/qualification/2026-08-27-h2-global-resource-concurrency.json` ran cold
and warm mixed chat/model/build/TTS/verification lifecycle trials at
concurrency 1, 2, 4, and 8. It completed 256 workloads and 512 broker events,
selected concurrency 2 by the declared evidence rule, passed all acceptance
gates, and closed with no active lease, process binding, or activity binding.
Broker integrity passed.

The first invocation exposed a missing source import path in the qualification
command, and the next exposed an unrealistic fixed RAM request in the trial
fixture. Both were corrected directly; neither was retried indefinitely or
recorded as a pass. The successful evidence contains the final exact inputs
and observations.

This is a CPU-only foundation qualification. It is not a GPU/VRAM benchmark, a
real provider answer-quality evaluation, an engine throughput claim, or a
competitor comparison. Those gates remain explicit.

## Remaining integration work

- Route served TTS submissions and optional-component build transactions
  through these production seams rather than only their qualified lifecycle
  boundaries.
- Put the durable operation graph and owner cancellation delivery from H3 on
  top of the ready-frontier scheduler.
- Add qualified Linux process containment and whole-distro shutdown ownership
  in H4.
- Extend provider pricing from conservative per-token microunits when exact
  provider input/output/cache schedules are deliberately configured.
- Run mixed real-engine GPU/VRAM and local-model qualification only when the
  user makes the GPUs available.
- Rebuild and relocate-qualify the portable distro before claiming this source
  implementation is inside the promoted artifact.

## Verification

The focused H2 gate covers contracts, concurrent admission, restart recovery,
process/activity fencing, provider quota settlement, exact native processes,
critical paths, fairness, cooperative preemption, exclusive workspaces,
system observation, concurrency selection, adaptive lowering, model-runtime
integration, TTS lifecycle integration, and bootstrap configuration. Broad
Ruff is clean. The exact closing repository-wide result is recorded in
`docs/reports/harness/2026-08-27-AR-H2-GLOBAL-RESOURCE-SCHEDULER-REPORT.md` after the final
integration run.

## Amendment 2026-10-30: busy means get in line

The owner's direction on 2026-10-30: "Speed is King, Quality is God. I want
high concurrency EVERYWHERE possible, I want all main orquestrator and sub
orquestrators all working concurrently. There is a loaded model pool that
serves the different models and AI. Use it immediatle when called and
available, if the item in the pool is busy get in line, there are back ups
too." and "pool to me means ALL available loaded endpoins, anything that is up
and connected".

`GlobalResourceBroker` stays the single admission authority and
`GlobalWorkScheduler` stays the only owner of scheduled work. What changes is
how a busy pool member answers:

- Route lines. A call whose task is already admitted waits for a free slot on
  its route instead of failing. Every route owner uses the same line, reports
  `queued_invocation_count` and admits nothing on its own.
- Chat turns. A chat turn refused only for free capacity waits for a release.
  Refusals that waiting cannot cure stay immediate. A waiting chat goes ahead
  of batch work on its provider only while a provider slot is all it lacks, so
  it never holds back slots it could not use.
- Provider ceilings. Every provider now defaults to `DEFAULT_PROVIDER_SLOTS`.
  A provider ceiling is shared by all routes of that provider. Each route's
  line and the host budget bound real work, and a saved provider limit
  replaces the default.

Time in a line does not spend a phase budget. Workflow deadlines, Stop,
shutdown and lease expiry keep running.

Not changed yet: `models.inference` still refuses at the broker, direct or
nested, and so does the connection check. The design for those waits is not
done. Which backups run after a line is a separate setting.
