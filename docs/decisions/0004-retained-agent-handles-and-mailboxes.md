# ADR 0004: Retained-agent handles and bounded mailboxes

## Status

Approved and implemented as a transport-neutral foundation contract.

## Context

Rocko must be able to admit a worker or sub-orchestrator without blocking the
parent turn until that child finishes. The parent needs a durable handle that
survives turns and compaction, while results, questions, steering, evidence,
and cancellation travel through an ordered typed channel. This cannot depend
on keeping a model call, process object, or private transcript in memory.

## Decision

- Successful admission returns a `RetainedAgentHandle` immediately. The handle
  records its session, stable child and parent IDs, role, lifecycle state,
  visibility scope, deadline, resource-lease IDs, revision, and recovery
  checkpoint reference.
- Lifecycle changes use optimistic revision checks and an explicit transition
  graph. Stale or illegal changes cannot overwrite current state.
- Active and terminal agents may publish a newer checkpoint without inventing
  a fake lifecycle transition. A released handle is immutable.
- Each retained agent has an `AgentMailboxSnapshot` with monotonic message
  sequence numbers and a revision.
- Messages record sender, recipient, type, visibility, state, timestamps,
  deadline, JSON payload, and typed artifact references.
- Delivery, acknowledgement, rejection, expiry, and cancellation are explicit
  transitions. Deadline comparisons use caller-supplied observations so the
  authority remains deterministic and testable.
- One encoded message is limited to 32,768 bytes. A mailbox is limited to 128
  messages and 262,144 bytes. Admission returns explicit backpressure rather
  than waiting indefinitely or discarding an older message.
- Terminal queue entries may be released only through a bounded sequence after
  publication to the durable event journal. Nonterminal entries cannot be
  purged by that operation.
- Model-facing mailbox selection is state-filtered, ordered, and byte-bounded;
  omitted message IDs are reported rather than silently lost.

## Visibility boundary

This foundation records the six visibility scopes defined by Rocko's design:
private, resource metadata, summary, read, collaborative, and delegated
control. It does not yet decide whether a particular caller holds a grant.
Later authorization adapters must check the caller's independently versioned
visibility, communication, and control grants before reading or mutating a
mailbox. Recording a broad scope never grants access by itself.

## Rejected alternatives

- Block the parent model call until every child finishes.
- Store child task handles only in prompt text or process memory.
- Copy full child transcripts into the parent mailbox.
- Use an unbounded in-memory queue.
- Treat missing acknowledgement as successful delivery.
- Purge old live messages automatically to make room.
- Let stale lifecycle or mailbox writers win by arrival order.

## Deferred work

This decision does not launch models or processes, allocate resource leases,
persist the event journal, authorize visibility grants, expose a transport, or
render a UI. Those adapters will use these contracts. The user will be shown
the proposed AR UI scope before UI implementation begins.

## Verification

Contract schemas and pure authority tests cover immutable round trips, mapping
coercion, scoped artifact references, lifecycle legality, checkpoint refresh,
deadlines, revision conflicts, ordered enqueue, duplicate IDs, recipient
binding, delivery and acknowledgement, expiry, cancellation, terminal-only
release, message-count and byte backpressure, bounded selection, malformed and
cyclic JSON, recovery from serialized snapshots, and full repository
regressions.
