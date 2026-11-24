# Content-free observability and resources

## Product boundary

Agent Rocko exposes operational truth through the existing application-service
catalog and the one authenticated ingress. Internal callers use the same
bindings directly. No dashboard server, donor port, second Python, venv, GPU,
or model is required.

The two read capabilities are:

- `observability.read`: capabilities, summary snapshot, durable event query,
  identity trace, collector health, and a safe operational-log projection;
- `resources.read`: live host-counter snapshot plus H2 broker snapshot and
  durable broker events when H2 is enabled.

Both support bounded event streaming. Reconnect by durable generation and
sequence cursor. A generation mismatch returns a replacement snapshot. Never
treat the stream itself as the system of record.

## Content boundary

The default plane contains operational metadata only. It rejects protected or
credential-shaped field names, supports bounded scalar dimensions, and fixes
`content_included` to false. It must not receive prompts, completions, message
content, memories, tool arguments/results, credentials, source/output paths,
reference audio, media contents, or artifact bytes.

The `logs` action projects only event identity, time, severity, component,
safe correlations, outcome, duration, redaction counts, and truncation state.
It deliberately omits the comprehensive log's message and details fields.

## Truth semantics

An observation is not proof that a capability is ready, a model is loaded, an
operation is complete, or an output passed review. Those states remain owned by
their application authorities.

Measure status and arithmetic rules are strict:

- `known`: observed numeric data;
- `estimated`: numeric data produced by a declared estimate;
- `included`: numeric usage whose incremental provider charge is included;
- `local_hardware`: numeric local execution cost semantics, not a remote bill;
- `unknown`: null, never a synthetic zero.

Only `delta` values are totaled. `cumulative` CLI counters remain cumulative.
`gauge` values expose the latest reading. `distribution` values expose bounded
count/minimum/p50/p95/p99/maximum summaries and retain each raw event.

Collector state, freshness, and completeness are independent. A healthy
adapter can still be partial; a once-healthy adapter can become stale. A source
with no adapter is `unavailable`, not an empty healthy dataset.

## Current live sources

- Application-service invocation/stream lifecycle: live and content-free.
- Optional harness model completions: live when the harness is enabled. Token,
  latency, first-output, CPU, RSS, request/response byte, stream-count, route,
  model, provider, session, request, and operation correlations are retained.
- Host counters: live when the qualified common `psutil` source initializes.
- H2 resources: live when the global resource broker is enabled.
- Comprehensive operation logs: available through the separately sanitized
  `logs` projection.
- Provider/model metering: receives the same content-free model execution
  observations as the harness meter.
- Context and memory receipts: receive projection sizes, item counts, loss
  identity, checkpoint/session/operation correlations, and never projected
  content.
- Training/update, governance/incident, and evaluation/regression: receive
  semantic projections of already-sanitized durable operation-log records.
  Failed operations also produce incident observations.

These adapters report adapter health, not proof that a source has recently
produced work. Freshness becomes stale normally when no matching event arrives.
The six TQ `isolated_side_work` fixture datasets are never imported as
production facts.

## Remote request shapes

After obtaining a scoped remote credential, use the catalog-discovered routes
on port 10190. The transport supplies the common request envelope; the service
payload examples are:

```json
{"action":"snapshot","since_ns":1}
```

```json
{"action":"trace","identity_name":"operation_id","identity_value":"operation-1","after_sequence":0,"limit":100}
```

```json
{"action":"collectors"}
```

```json
{"action":"events","after_sequence":0,"limit":100}
```

Resource examples are:

```json
{"action":"snapshot"}
```

```json
{"action":"events","after_sequence":0,"limit":100}
```

These are read actions. Approval, cancellation, routing, incident handling,
component changes, model lifecycle, training changes, and shutdown continue to
use their own scoped capabilities.

## Storage and failure behavior

The normalized store is
`$AR_STATE_ROOT/observability/observability.sqlite3`. Event count and database
bytes are bounded. At the bound, ingestion fails closed and collector health
records the failure; AR does not silently delete history. Event and source
cursor replay is idempotent only when the exact hash matches. Conflicting reuse
is rejected.

Telemetry delivery is deliberately non-authoritative for application results:
an observability failure cannot turn successful work into failure or failed
work into success. The operational debug log retains a content-safe failure
code so the degraded collector can be diagnosed.

## Future Operations Center

The Model Meter, Context & Memory Observatory, Model Training Dashboard,
Operations Governance Console, Incident Command Center, and Evaluation &
Regression Lab remain UI/design donors for one future Operations Center. Their
schemas, reducers, information hierarchy, test ideas, and useful components
may be adapted later. Their standalone Next/Vite workers, fixture stores, and
control behavior are not runtime authorities. The user must be told before any
visual UI implementation begins.
