# ADR 0003: Typed bounded control workspace

## Status

Approved and implemented as a transport-neutral foundation contract.

## Context

Agent Rocko needs working state that survives model turns without repeatedly
placing whole plans, inventories, evidence sets, and intermediate results in a
prompt. That state must be checkpointable and useful to local, hosted, and CLI
workers, but it must not become an unrestricted hidden notebook or a second
execution authority.

The Prime Agent review reinforced the usefulness of a persistent typed
workspace. Rocko keeps this capability inside its existing session, artifact,
event, checkpoint, and evidence boundaries.

## Decision

- `ControlWorkspaceSnapshot` is the complete deterministic state of one named
  control workspace at one nonnegative revision.
- `ControlWorkspaceEntry` stores one named value with an explicit type:
  `text`, JSON data, or an `artifact_ref`.
- Entries may cite their source event, preserving provenance without embedding
  transport or executor objects.
- Values must be finite, acyclic JSON. Caller-owned mutable containers are
  detached and exposed as immutable projections.
- One inline value is limited to 65,536 encoded UTF-8 bytes. The whole
  workspace is limited to 256 entries and 262,144 encoded bytes. Larger data
  belongs in an artifact and enters the workspace only by typed reference.
- Updates use optimistic revision checks. A stale writer cannot overwrite or
  erase newer state; unchanged writes are deterministic no-ops.
- Prompt projection is explicit, key-selectable, ordered, deduplicated, and
  byte-bounded. Missing and omitted keys are reported separately.
- The serialized snapshot is the checkpoint projection. Storage adapters may
  persist that projection atomically without inventing new state semantics.

## Rejected alternatives

- Keep all working data in the live prompt or conversation transcript.
- Expose a mutable process-global dictionary to workers.
- Add an unrestricted IPython/Jupyter notebook as canonical agent state.
- Truncate oversized JSON silently.
- Allow last-writer-wins updates without a revision precondition.
- Load every workspace entry into every model turn.

## Deferred work

This decision does not yet add a database, notebook kernel, code executor,
artifact store, prompt compiler, socket, or UI. Those components will consume
the typed authority later. Before AR UI implementation begins, the proposed UI
scope will be shown to the user as requested.

## Verification

The JSON schemas and pure authority are covered by focused tests for schema and
runtime agreement, direct mapping coercion, immutable round trips, canonical
ordering, duplicate keys, invalid and cyclic JSON, artifact references,
encoded-byte limits, optimistic revisions, unchanged writes, stale removals,
bounded projection, missing keys, invalid bounds, and serialized checkpoint
input.
