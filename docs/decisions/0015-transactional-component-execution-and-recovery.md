# ADR 0015: Transactional component execution and recovery

Date: 2026-08-27

Status: accepted and initially implemented

## Context

ADR 0014 gives AR a strict opt-in catalog, deterministic planning, cost and
confirmation visibility, and durable installed state. It intentionally runs no
install commands. The next backend boundary must prevent a reviewed plan from
becoming a loose sequence of partially applied downloads, builds, file writes,
and state edits.

An installer must fail if the catalog, selected target, costs, confirmation, or
installed-state revision changes after review. A multi-component selection must
not publish successful state until every staged result passes verification. A
failure or process interruption must either restore the old installation or
leave enough durable evidence for deterministic restart recovery.

## Decision

`OptionalComponentPlanner` now emits a deterministic SHA-256 `plan_digest` over
the complete plan. `ComponentTransactionExecutor` accepts only that reviewed
plan, rechecks its digest, replans against the current catalog and installed
state under one cross-process execution lock, and requires exact digest
equality. Stale, tampered, blocked, unconfirmed, duplicate-operation, or
driverless plans fail before a transaction journal or installation mutation.

The executor performs these ordered phases:

1. recover every earlier nonterminal transaction;
2. initialize explicit restart-safe driver receipts;
3. stage and verify every actionable dependency group and component;
4. commit and verify every staged target;
5. commit all exact installed targets to component state in one atomic revision;
6. remove backups/staging and mark the journal complete.

All installed-state changes from one transaction use
`OptionalComponentStateAuthority.apply_install_transaction`. It accepts only
catalog-qualified exact version/ref targets and commits all component and
shared-group rows with one revision increment. Until that succeeds, the prior
installed state remains authoritative.

Each transaction has a strict, bounded, atomically replaced journal beneath
`/var/lib/agent-rocko/components/transactions`. The contract is
`contracts/product/optional-component-transaction.schema.json`. Journals bind
transaction, operation, plan digest, catalog fingerprint, starting state
revision, ordered steps, explicit driver keys, exact targets, receipts, phase,
failure, and recovery outcome.

On restart:

- if the one atomic state commit does not match the journal's operation and
  exact targets, drivers roll every prepared/committed step back in reverse;
- if the state commit does match, the installation is authoritative and
  recovery verifies live targets and finishes cleanup rather than undoing it;
- a missing driver, unsafe receipt/path, failed rollback, or failed cleanup
  remains `recovery_required` and blocks new installation work.

Transaction, step preparation, step commit, rollback, state commit, failure,
and recovery events use `OperationDebugLog`. Credential-shaped failure text is
redacted in both logs and journals.

## Initial driver

`ManagedTreeInstallDriver` is the first qualification driver. It copies only an
explicitly mapped, pre-reviewed source tree into an AR-owned managed root. It
rejects symlinks and non-regular payloads, limits file count and total bytes,
hashes every file, verifies the staged and committed manifests, uses same-root
atomic renames and backups, binds every recovery receipt to canonical source,
target, staging, and backup paths, and restores an earlier tree on failure.

There is deliberately no generic shell/subprocess driver. This slice does not
install Python packages, build native engines, download archives, acquire model
weights, create a venv, or execute a real catalog component. Production package,
native-build, and CLI drivers require their own exact locks, integrity rules,
bounded command/output contracts, probes, and rollback evidence before they are
registered.

## Consequences

- User review is bound to exact executable intent rather than a component name.
- Shared groups and components publish installed state together, once.
- An ordinary failure restores all already committed steps in reverse order.
- Process interruption before state commit rolls back on restart; interruption
  after state commit finishes verification/cleanup on restart.
- A state CAS race after filesystem commit forces filesystem rollback.
- One operation ID cannot ambiguously identify two component transactions.
- Completed/rolled-back journals are bounded and pruned; operation logs retain
  the cross-component audit record under their separate bounded policy.
- No UI is introduced. The user must be notified before UI implementation.

## Verification

Focused tests cover plan determinism and tamper rejection, strict journal JSON
Schema validation, multi-step dependency/component commit with one state
revision, exact state targets, no-change behavior, stale plans, blocked and
unconfirmed plans, missing drivers, duplicate operation identity, concurrent
same-revision execution, ordinary post-commit rollback, reverse multi-step
rollback, state-CAS races, preparation failure with an untouched old target,
simulated interruption before and after state commit, restart recovery in both
directions, manifest integrity, path containment, source symlink rejection,
operation events, and credential redaction.
