# Protocol stdio and context-checkpoint production composition

Date: 2026-08-31

Status: implemented and focused-qualified; no UI work

## Result

Two previously implementation-only foundation seams are now part of normal
Agent Rocko production composition:

1. the installed `agent-rocko-mcp` and `agent-rocko-acp` commands expose MCP
   and ACP over bounded newline-delimited stdio without opening another port;
2. `orchestrators.manage?action=context_checkpoint` commits a verified
   immutable context checkpoint for an authorized master or sub-orchestrator
   capsule.

The default model runtime also uses `CheckpointAwareContextProjector` over the
same `HarnessEventStore` and `ImmutableHarnessArtifactStore`. Restored context
is therefore hash-checked against canonical event history, and only the tail
after the latest verified checkpoint is added to a model request.

## MCP boundary

The MCP console entrypoint builds one local-operator, read-only projection of
the canonical durable graph, implementation index, historical archive, and
event store. It exposes no operation mutation or generic donor-tool executor.
All method authorization remains in `HeadlessCallerAuthority` and
`AgentRockoHeadlessApi`; MCP owns protocol translation only.

MCP adds no listener and no public or private port. Standard output contains
protocol records only. Logs remain in the AR log root.

## ACP boundary

The ACP console entrypoint uses the one configured `ModelHarnessRuntime`, its
existing provider adapters, event store, artifact store, resource governor,
and routing policy. It rejects startup unless the optional harness is
explicitly enabled and configured. Workspace roots are exact canonical paths;
additional directories and ACP-managed MCP servers remain disabled.

Provider CLI processes, when used, are registered in an ACP-bridge-specific
`DistroProcessContainment`. EOF, protocol failure, or normal exit stops and
verifies only those exact owned children. It does not issue whole-product
shutdown against an already running AR instance.

## Stdio transport invariants

- one request per JSON line and ordered processing per connection;
- request and response byte bounds come from the MCP/ACP protocol authority;
- blank, multiline-response, unterminated, and oversized records fail closed;
- oversized input is drained in bounded pieces only through its current line;
- responses and ACP notifications share one locked writer and are flushed;
- no shell, reflection registration, hidden retry, or arbitrary command input.

## Context checkpoint boundary

The management action accepts an exact capsule, checkpoint ID, trigger,
summary, projected-byte ceiling, observation timestamp, and command ID. It:

1. enforces the caller's durable orchestrator subtree authority;
2. reads the canonical capsule session stream;
3. verifies the previous immutable checkpoint before linking it as parent;
4. retains required context and group-safe messages under the explicit bound;
5. records omissions with an exact loss receipt;
6. publishes the checkpoint as an immutable harness artifact;
7. commits a hash-bound `context.checkpoint.committed` event; and
8. returns content-free identities, hashes, counts, and byte totals.

An exact command replay verifies and returns the existing immutable artifact.
Changed checkpoint identity, trigger, summary, timestamp, capsule, or an
incompatible smaller byte ceiling conflicts instead of silently rebuilding
against a later stream head.

## Qualification

Focused verification completed:

- 10 MCP/ACP/stdio tests passed;
- 47 checkpoint/runtime/bootstrap tests passed;
- 35 checkpoint plus model-runtime tests passed after the management action;
- the production management-action test passed, including restore, exact
  replay, and changed-input conflict;
- Ruff passed for all changed Python and test files.

No listener, model, browser, GPU workload, donor daemon, or UI process was
started. No AR-owned process remained after the checks.

## Persisted routing-policy upgrades

The production specialist policy advancement exposed a deliberate restart
fence: an older session could not execute under a different installed policy.
That fence remains, but it now has an explicit application-service recovery
path instead of stranding valid history.

`orchestrators.read?action=routing` returns a content-free snapshot containing
the persisted and installed policy hashes, exact-match state, rebind need,
rebind readiness, and any paused or receipt-indeterminate model attempts.

`orchestrators.manage?action=routing_rebind` advances one exact capsule session
only when all of these checks pass:

1. the caller has authority over that capsule subtree;
2. the session exists and its immutable system policy still matches;
3. the supplied previous policy hash equals the durable policy head;
4. the cross-process session execution lease is available;
5. every chat and native-inference model attempt has a terminal receipt; and
6. the command ID, timestamp, old hash, and new full policy form one exact
   replay identity.

The command appends `routing.policy.rebound` followed by a new
`routing.policy.bound` event. It never deletes or edits prior conversation,
checkpoint, routing, or execution events. Exact replay returns the original
receipt; stale hashes, changed command input, later policy movement, paused
work, and indeterminate work fail closed. Startup still performs no automatic
migration.

Focused qualification added three runtime restart/rebind tests and one normal
application-service test, including history preservation, status before and
after migration, exact replay, stale-input conflict, paused-work refusal, and
continued chat after rebind. Ruff passed for the changed runtime, fabric,
service, and tests.
