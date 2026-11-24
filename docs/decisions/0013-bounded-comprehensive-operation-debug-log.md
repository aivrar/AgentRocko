# ADR 0013: Bounded comprehensive operation and debug logging

Date: 2026-08-27

Status: accepted and initially implemented

## Context

Agent Rocko needs a tell-all operational record capable of reconstructing
installation, build, routing, inference, tool, agent, media, lifecycle,
failure, cancellation, and cleanup behavior. Existing raw engine stdout files
do not provide stable identities, structured correlation, deterministic
redaction, rotation, or restart-safe queries.

Logging must be detailed without leaking credentials or allowing log growth,
large payloads, or high-frequency events to bloat or stall the distro.

## Decision

AR owns one structured operation log authority. Its canonical Linux files are:

- current events: `/var/log/agent-rocko/operations.jsonl`;
- cross-process coordination: `/var/log/agent-rocko/operations.lock`;
- compressed rotations: `/var/log/agent-rocko/operations.*.jsonl.gz`.

Each event conforms to
`contracts/product/operation-debug-event.schema.json` and records an event ID,
nanosecond timestamp, severity, event type, component, message, correlation
identities, structured details, outcome, duration, process/thread identity,
redaction paths, and truncation state.

`OperationDebugLog` provides:

- JSONL append with one encoded write per event;
- thread and cross-process locking around append, rotation, and reads;
- durable fsync for lifecycle context events and all error/critical events;
- bounded strings, collection sizes, nesting, records, files, archive count,
  and query count;
- deterministic recursive secret/private-content redaction, including command
  flag values and inline credentials;
- byte-payload length plus SHA-256 instead of raw binary content;
- hash-bearing overflow summaries rather than oversized records;
- gzip rotation, retention, restart reading, filters, and corruption failure;
- paired started/completed or started/failed operation events with elapsed time
  and bounded exception stack traces.

Mutating operations that require this evidence fail before execution if their
required start record cannot be committed. Logging errors are not silently
treated as successful operation evidence.

## Initial integration

The real AR-owned MiniMax Music 3 runtime path now logs load, generation, and
unload from the runtime supervisor. It includes resolved runtime roots/ports,
request shape, placement, public result, timing, failures, and stack traces.
Prompts and credential-like fields are redacted; raw private worker paths are
not published.

This is the first production integration, not a claim that every existing AR
operation is already instrumented. Each future coding slice must add logging
to its execution, failure, cancellation, and cleanup boundaries. Existing
operations will be migrated deliberately through the same authority.

## Consequences

- Dashboards and diagnostic bundles can consume one schema instead of parsing
  unrelated prose logs.
- TQ side-work observability concepts have a real AR event foundation to build
  upon later.
- Compatible details remain comprehensive, while secrets, protected content,
  and large binary bodies are represented safely rather than copied.
- Rotation and lazy queries bound disk, memory, and startup impact.
- Raw engine stdout may remain as a subordinate component log, but it is not
  the authoritative cross-component operation history.
- No UI is introduced by this decision. The user must be notified before the
  first UI implementation begins.

## Verification

Focused tests cover schema validity, durable restart reads, filtering,
redaction, byte hashing, record overflow, rotation/retention, success/failure
pairing, exception stacks, concurrency, corruption, symlink refusal where the
platform permits it, configuration bounds, and the integrated MiniMax
lifecycle.
