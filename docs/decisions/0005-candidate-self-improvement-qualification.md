# ADR 0005: Candidate-based self-improvement qualification

## Status

Approved and implemented as a transport-neutral foundation contract.

## Context

Rocko is intended to learn and help build itself, but an ordinary model turn
must never rewrite the immutable core prompt, authority rules, trusted skills,
or routing policy in place. Successful and failed trajectories may suggest an
improvement; suggestion is not deployment.

## Decision

- A `CandidateDelta` represents one small proposed memory-policy,
  prompt-supplement, routing-policy, skill, or subagent-specification change.
- The candidate records base and candidate versions, proposer, time,
  provenance, canonical SHA-256 payload hash, and a finite JSON payload limited
  to 65,536 encoded bytes.
- The base and candidate versions must differ. The immutable core is not a
  candidate type and cannot be changed through this authority.
- H4 adds `code_build` for an isolated, hash-bound candidate release. It does
  not make the immutable authority core mutable: the effect policy, independent
  evaluation/review, guardian promotion, health, and rollback rules remain
  outside and above the candidate payload.
- Evaluations name their replay cases, evidence, evaluator, result, and time.
  The proposer cannot evaluate its own candidate.
- A failed evaluation rejects the immutable candidate. A corrected proposal is
  a new candidate with a new ID and hash rather than a mutation of the failed
  record.
- Promotion requires at least one passing evaluation and a separate approved
  review. The reviewer can be neither the proposer nor an evaluator.
- Qualification, activation, disablement, supersession, and rollback use
  optimistic revisions. Recovered state is rejected if its lifecycle does not
  contain the evaluation/review evidence required by that state.
- Activation records the prior active candidate. Supersession records the exact
  replacement. Rollback returns the exact prior candidate that a deployment
  adapter must restore.
- Candidate qualification never directly edits a prompt, skill, policy, or
  runtime. A later transactional deployment adapter applies the qualified
  delta, verifies it, records receipts, and can atomically restore the prior
  version.

## Rejected alternatives

- Let a model rewrite its live system prompt after one successful turn.
- Promote learned skills without replaying both relevant successes and
  failures.
- Permit proposer self-evaluation or evaluator self-review.
- Mutate a failed candidate until it passes, losing provenance.
- Deploy from prose review without a content hash or exact evidence IDs.
- Disable a candidate by deleting its history.
- Store a supersession or rollback target only in a transient response.

## Deferred work

This decision does not implement replay execution, provider selection,
artifact persistence, skill packaging, deployment, or automatic promotion.
Those components consume this authority later. Automatic promotion remains
deferred until the single-machine foundation has extensive qualification.

## Verification

Runtime and JSON-schema tests cover immutable payloads, canonical hashes,
version identity, provenance, malformed and oversized JSON, evaluation and
review evidence, recovery-state coherence, candidate binding, independence,
failed gates, duplicate and colliding evaluations, stale revisions,
activation, disablement, supersession, durable replacement links, rollback,
and recovery from serialized state.
