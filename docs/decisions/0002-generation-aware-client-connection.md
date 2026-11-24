# ADR 0002: Generation-aware client connection and projection authority

## Status

Approved and implemented as a transport-neutral foundation contract.

## Context

Agent Rocko will expose the same running sessions through native UI, CLI, API,
Canvas, automation, and detachable workspaces. A reconnecting client must not
retain stale cards, lose live work, duplicate events, or become a second owner
of execution. Later UI development therefore needs a stable client/runtime
boundary before it chooses a rendering framework or transport.

The Prime Agent architecture review reinforced the value of coherent snapshots,
generation-aware event cursors, and reconnectable clients. Rocko retains its own
stronger resource, evidence, recovery, and authority model.

## Decision

- `ConnectionCursor` identifies one monotonic `{generation, sequence}` position.
- `ConnectionSnapshot` is the complete authoritative projection for one session
  at one cursor. Replacing a snapshot replaces the entire state and therefore
  removes fields that no longer exist.
- `ConnectionEvent` is one ordered top-level delta with explicit `changes` and
  `removed_keys`. Removal is never inferred from an omitted field.
- An event applies only when its session and generation match and its sequence
  is exactly the next sequence.
- Duplicate and retired events are harmless no-ops. Sequence gaps and events
  from a newer generation require a replacement snapshot.
- Same-cursor snapshots with different content are rejected as conflicts.
- Replay is ordered and bounded. Exceeding the bound or encountering a gap
  returns a resynchronization requirement instead of guessing.
- Contract values accept JSON-compatible state only, detach from caller-owned
  mutable input, and serialize without transport-specific framing.
- UI, CLI, API, Canvas, and automation adapters must consume these semantics
  rather than implement separate execution-state rules.

## Portability rule

Serialized paths and identifiers are data owned by their source runtime. Client
inspection must not reinterpret or normalize them through the host operating
system merely for display. The checkpoint status adapter preserves foreign
Windows and POSIX path spellings verbatim.

## Rejected alternatives

- Let each UI or transport maintain an independent best-effort state cache.
- Apply events after a sequence gap and hope missing events were unimportant.
- Treat a newer worker generation as a continuation of an older projection.
- Infer stale-state deletion from missing event fields.
- Send an unlimited replay after reconnect.
- Put rendering callbacks or transport objects into the canonical contract.

## Deferred work

This decision does not yet implement a socket, HTTP stream, native UI, event
journal, or snapshot store. Those adapters will be added against this contract.
The user must be shown the proposed AR UI scope before UI implementation begins.

## Verification

The contract schemas and pure authority are covered by focused tests for JSON
round trips, detached immutable state, generation replacement, duplicates,
stale events, cursor conflicts, sequence gaps, explicit removals, heartbeat
events, replay bounds, session mismatches, and resynchronization behavior.
