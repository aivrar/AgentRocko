# ADR 0037: content-free observability and resource read plane

## Status

Accepted for the pre-UI backend on 2026-08-28. Qualified with limits: the
common authority, service boundary, resource projection, application-service
audit feed, and harness model-meter feed are implemented; future domain
adapters report `unavailable` rather than serving dashboard fixtures as live
data.

## Context

The six TQ `isolated_side_work` products explored a Model Meter, Context &
Memory Observatory, Model Training Dashboard, Operations Governance Console,
Incident Command Center, and Evaluation & Regression Lab. They contain useful
information architecture, schemas, reducers, fixtures, and UI experiments, but
they never became one production data authority. Copying their sample workers
or fixture data would create competing truth, misleading health, and multiple
dashboard backends.

Agent Rocko instead needs one remote-accessible, read-only plane behind the
same authenticated ingress as every other product capability. It must preserve
cross-system identity, distinguish missing/stale/partial/estimated data from a
healthy zero, retain history independently of live streams, and exclude
prompts, completions, tool data, credentials, and artifact contents.

## Decision

`ObservabilityAuthority` is the single normalized observability event and
collector-health authority. It uses a bounded SQLite database under AR state,
DELETE journaling and FULL synchronization, immutable event hashes,
exactly-once `(event_id)` and `(source_id, source_cursor)` fences, a durable
generation, monotonic sequence cursors, indexed correlation identities, and
fail-closed storage limits. Reusing an event or source cursor with different
data is a conflict. Events are never silently dropped or rotated at the bound.

Every normalized event declares:

- domain, type, source, source cursor, occurrence and observation times;
- the applicable request, trace, operation, session, capsule, worker, route,
  model, placement, endpoint, job, artifact, incident, evaluation, training,
  component, and update identities;
- bounded content-free dimensions and exact measures;
- outcome, confidence, redaction policy, and `content_included=false`.

Measures keep `cumulative`, `delta`, `distribution`, and `gauge` semantics
separate. Their value state is `known`, `estimated`, `included`,
`local_hardware`, or `unknown`. Unknown is represented by null and can never be
manufactured as numeric zero. Delta totals never sum cumulative provider
counters. Distribution summaries expose bounded count/minimum/p50/p95/p99/
maximum groups without weakening the durable raw event history.

Collector definitions and health are durable. State, freshness, completeness,
attempt/success time, coverage interval, watermark, accepted/dropped/rejected
counts, and error code remain separate. AR registers the application-service
audit, host counters, H2 broker, provider metering, context/memory, training,
governance/incident/update, and evaluation/regression sources. A source that
does not have a real adapter is explicitly `unavailable` with unknown
freshness/completeness.

`observability.read` and `resources.read` are frontend-neutral application
services and authenticated `/api/v1` capabilities on the one AR ingress. They
provide bounded snapshots, history queries, identity traces, collector health,
safe operational-log projections, H2 state/events, and live host counters.
Their streams replay durable cursor pages; streams are delivery hints, not a
second history authority. Neither capability contains a control action.

Application-service lifecycle events are recorded in both the comprehensive
operation log and normalized observability store through independent sinks, so
failure of either sink cannot alter an invocation result or suppress the other
sink. The optional harness sends a separately bounded, content-free model
execution receipt after successful execution. Native Codex and Grok CLI usage
is labeled cumulative; request-shaped provider usage is delta. Local execution
cost is labeled `local_hardware`; unpriced remote cost stays unknown rather
than becoming zero. Telemetry failure never changes model success or failure.

The public schemas are
`contracts/product/observability-event.schema.json` and
`contracts/product/observability-collector.schema.json`.

## Consequences

- Future Operations Center screens can share one data vocabulary and remote
  API without creating a new backend, port, Python, venv, scheduler, or state
  owner.
- The isolated dashboards remain design donors only. None is presented as a
  live product today.
- Read access does not grant approval, cancellation, routing, incident, model,
  training, update, or shutdown control.
- More adapters can be added source by source without changing event identity,
  cursor, health, or public service semantics.
- Full context/memory, training, incident, governance, and evaluation domain
  feeds remain blocked on their real authority adapters. Their absence is
  visible in collector health and is not a reason to fabricate fixture data.

## Excluded alternatives

- Serving each donor dashboard worker as a separate application or port.
- Reading mutable fixture stores as production telemetry.
- Scraping private worker ports or logs as an implicit control plane.
- Logging raw prompts, completions, memories, tool values, secrets, paths, or
  artifact contents in the default observability plane.
- Treating a live stream as durable history, adding silent retention loss, or
  totaling cumulative CLI counters as per-request usage.
