# ADR 0006: Restartable repository-work vertical slice

## Status

Approved and implemented as a backend, transport-neutral composition. Native
UI implementation remains deferred until the user is notified.

## Context

Rocko already had separate authorities for conversation, inspection,
assignment ownership, evidence, verification, independent review, operation
completion, client connections, control workspaces, and retained agents. A
real operation needs those authorities to survive a restart as one coherent
unit without creating another competing lifecycle or presenting stale runtime
state to a client.

## Decision

- `FrozenWorkPath` remains the sole authority for the repository-work
  lifecycle. The vertical slice does not duplicate its phases or gates.
- `RepositoryVerticalSlice` composes the work path with one bounded control
  workspace, one retained worker and mailbox, artifact identities, and one
  complete generation-aware client snapshot.
- Accepted transitions cover repository inspection, bounded delegation,
  retained-worker recovery/resume, worker evidence, ownership-scoped
  verification, independent review, and receipted completion.
- Every accepted transition produces a new immutable composition and advances
  the client cursor. The atomic driver persists the complete checkpoint with a
  replace-based write.
- Contract-spine identities are durable value identities. Exact canonical
  reconstruction after restart is valid; authority admission and complete
  identity context provide the boundary, never process-local Python object
  identity.
- Restart begins a new client generation at sequence zero. A previously
  running retained worker becomes `waiting` with a checkpoint ID; it must be
  explicitly resumed rather than appearing to keep running without process
  evidence.
- Client state is a complete projection of operation status, inspected paths,
  workspace revision and keys, retained-worker state, mailbox messages,
  artifact identities, verification, review, and completion. Reconstruction
  rejects a stale or conflicting projection.
- Cross-authority reconstruction rejects half-composed state: work without a
  retained worker, evidence without a completed worker, completion without a
  released worker, missing lifecycle workspace entries, mismatched identity
  contexts, and missing or mismatched mailboxes.
- Artifacts are bounded by count and encoded bytes. Large content remains out
  of the checkpoint and is represented by typed artifact identities.
- Failed transitions do not replace the prior checkpoint.

## Rejected alternatives

- Add a second phase enum above `FrozenWorkPath` and synchronize both.
- Persist the work path, mailbox, workspace, and client projection in separate
  files that can advance independently.
- Restore a running worker as running after restart without fresh process
  evidence.
- Let clients retain their prior projection across a runtime generation.
- Store full repository inspection or worker output inside the checkpoint.
- Allow the wrapper to invent review approval or completion evidence.

## Deferred work

The composition does not launch a model or process, store artifact bytes, or
implement a native UI. Runtime adapters will perform real inspection and work,
publish artifacts, and supply verification and independent-review results.
The future UI will consume the existing connection snapshot/event contract;
it will not become another execution owner.

## Verification

Focused tests run the complete backend path, interrupt and recover it through
a new connection generation, resume the retained worker, verify ownership,
record independent approval, complete with a receipt, and reconstruct the
identical terminal checkpoint. Negative tests cover self-review, premature
completion, elapsed recovery deadlines, foreign artifacts, stale client
projections, missing workers, missing workspace state, and failed-transition
atomicity. The complete repository regression suite passes.
