# ADR 0019: Durable recursive agents, context, knowledge, and headless control

Date: 2026-08-28

Status: accepted and foundation-qualified

## Context

ADR 0018 established one global resource broker and dependency-ready scheduler,
but AR still lacked the durable structures needed to continue large work across
agents, context limits, detachment, passivation, and process restart. The older
retained-handle and mailbox primitives were useful seams, not a complete active
agent graph. The implementation also lacked a durable recursive operation DAG,
verified context compaction/handoff, a searchable implementation map, private
historical recall, and a non-UI SDK surface over the canonical authorities.

The governing rules remain **No fancy precarious voodoo code** and **Speed is
King; Quality is God**. H3 must use explicit contracts, bounded work, ordinary
dependency injection, deterministic state projection, and independently
verifiable evidence. It must not create a second resource scheduler, event
authority, lifecycle store, public port, Python, venv, or hidden UI state.

## Decision

### One event-backed capsule graph

`DurableAgentGraphAuthority` projects one bounded capsule graph from the
canonical `HarnessEventStore`. It owns explicit master-orchestrator,
sub-orchestrator, worker, reviewer, and verifier capsules; parent/depth limits;
lifecycle state; mailboxes; visibility grants; teams; goals; and schedules.
Every mutation is revision checked and idempotent by command identity.

Visibility is permissioned separately from lifecycle authority. Private
content and messages are unavailable until an exact active grant permits the
requested action. Team, goal, and schedule updates replace complete typed
records under compare-and-swap revisions; no partial dictionary merge or
task-text interpretation is used.

Passivation requires a checkpoint identity and a live check against the H2
broker proving that the capsule owns no active global resource lease. H2
preemption cancellation is delivered as an exact durable mailbox control
message and then applied to the matching operation workload, lease, and fencing
token through a two-phase delivery router.

### One durable operation DAG over H2

`DurableOperationGraphAuthority` persists a complete `GlobalWorkGraph` as an
immutable content-addressed artifact and records its hash/reference in the
canonical operation stream. Its workload state binds attempt, lease, fencing
token, failure, and declared acceptance evidence. It consumes the H2 ready
frontier and broker directly; it does not introduce another queue or resource
authority.

Admission is bounded to 16 ready workloads per pass. If canonical commit fails
after resource admission, every receipt is compensated; incomplete cleanup is
raised as an integrity error rather than swallowed. Pause, resume, cancel,
steer, attach, detach, checkpoint bind, dependency-failure propagation, and
restart reconstruction are durable. A workload cannot complete until every
declared acceptance check passes, and an operation cannot complete until every
workload completes.

### Verified context compaction, fork, handoff, and restore

`VerifiedContextCheckpoint` retains exact selected messages and source-event
hashes while recording every omission in a loss receipt. Required constraints
remain exact even when located in the middle of a long context. Tool-call/result
groups are retained or omitted together. A narrative summary is explicitly
non-authoritative and never replaces exact evidence.

`ContextCheckpointStore` publishes immutable checkpoint artifacts, commits
their identities to the canonical source stream, and verifies every bounded
source range and retained event hash on restore. Handoff and fork require an
exact active `read_content` grant. `CheckpointAwareContextProjector` restores
the latest verified checkpoint and then projects only its canonical event tail.

### Rebuildable self-awareness and history projections

`ImplementationGraphIndex` is a bounded private SQLite/FTS projection of the
AR workspace. It inventories only explicit text file types, excludes secrets,
caches, generated content by default, and symlinks, and checks source metadata
around reads. Python symbols/imports/calls are parsed with the standard AST.
Strict capability records bind status, owner, build, ingress, tools, files,
dependencies, models, tests, permissions, and evidence hashes. Search cursors
are generation bound and user query terms are literal FTS terms.

`HistoricalArchiveIndex` is a rebuildable read model over canonical harness
events. A stream binding declares exact payload paths and capsule ownership;
there is no heuristic recursive payload scraping. Search is filtered by both
readable capsule and stream identities. Exact recall rereads and verifies the
canonical event, extracted content hash, binding hash, and recall receipt.
Full verification rescans every bound stream and compares it with the SQLite
and FTS projections.

### Transport-neutral headless access

`AgentRockoHeadlessApi` and `AgentRockoHeadlessClient` provide bounded JSON
request/response access to agent, operation, implementation, history, and event
authorities. Dispatch is an explicit method table, not reflection. Caller,
method, capsule, operation, control, stream, history, and implementation scopes
fail closed. The layer is bytes-in/bytes-out and creates no listener or process;
a future local CLI, ACP, MCP, or remote transport may project it without
becoming an authority.

## No-voodoo consequences

- Canonical events remain the authority; SQLite FTS indexes are disposable
  projections and expose verification/rebuild paths.
- Content extraction uses declared event types and payload paths. It does not
  guess secrets, topics, ownership, or intent from arbitrary text.
- Attach and detach are exact method comparisons. No suffix trick, reflection
  dispatcher, mutable default registry, monkeypatch, shell string, or runtime
  code generation is used.
- Context omissions, projection truncation, stale cursors, missing permission,
  revision conflict, cleanup failure, and hash mismatch are visible failures.
- Large graphs and event histories are paged iteratively with fixed limits;
  recursion is not used for unbounded reconstruction.

## Rejected alternatives

- Keep active agents only as in-memory objects or provider conversation IDs.
- Give each agent or operation its own resource queue.
- Treat a summary, vector-memory answer, or FTS row as canonical history.
- Index every payload string by heuristic and try to redact secrets later.
- Allow parent visibility to imply private child content access.
- Passivate a capsule while its H2 lease or attributed process may remain.
- Let UI attachment own or terminate an operation lifecycle.
- Expose a new HTTP listener for H3 when the shared ingress and a
  transport-neutral boundary already exist.

## Qualification evidence

The CPU-only integrated qualification in
`tests/foundation/test_h3_harness_qualification.py` completes a two-workload
operation across a child passivation and fresh authority reconstruction. It
retains an exact adversarial middle constraint, commits and restores an
immutable checkpoint, creates a permissioned handoff, indexes/searches private
history without leaking it to an outsider, releases exact H2 leases, wakes and
steers the child, reattaches a new client, passes every acceptance check, and
closes with no active lease or process binding.

The focused H3 gate reports 66 passed and 1 expected platform skip in 17.31
seconds. Ruff is clean across the H3 production and test scope. Exact source
hashes and commands are recorded in
`docs/qualification/2026-08-28-h3-durable-recursive-harness.json`.

No local model, GPU, provider credential, network provider, new port, second
Python, venv, inference engine, optional component, or UI was used.

## Honest remaining boundary

H3 is foundation-qualified, not a finished autonomous multi-agent product.
Remaining H3 work includes live model-backed recursive capsule execution,
qualified wall-clock schedule driving, physical process/container isolation,
semantic retrieval beyond explicit lexical history, million-event/large-graph
stress evidence, and end-user detach/rejoin behavior. Linux containment belongs
to H4; ACP/MCP and other ecosystem transports belong to H6. Those gaps must not
be converted into a 10/10 claim by adding interfaces without representative
qualification.

