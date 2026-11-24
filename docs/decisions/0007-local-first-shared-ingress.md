# ADR 0007: Local-first stable shared ingress and discovery

## Status

Approved and implemented as a transport-neutral local backend facade. Network
proxying, authentication, TLS, and remote publication remain deferred.

## Context

Rocko needs one stable user-facing address while its independently managed
services may move among internal loopback ports across launches. The repository
already had collision-safe listener leases, readiness-gated commitment,
capability discovery, deterministic replica selection, and conservative
registration recovery. What was missing was a single composition that kept the
stable ingress configuration and backend registry coherent.

## Decision

- `SharedIngressGateway` owns one stable loopback endpoint and delegates all
  backend lifecycle decisions to the existing listener authority.
- A backend listener cannot reserve the stable gateway port. Existing listener
  authority rules continue to reject collisions among backend ports.
- Backend reservations become discoverable and routable only after fresh,
  generation-matched readiness evidence is committed.
- Public discovery is endpoint-free. Route selection remains deterministic and
  returns the exact selected internal lease only inside the authority boundary.
- The gateway writes schema-version-2 `SharedIngressCheckpoint` records
  atomically. Version 2 stores the listener authority as `authority` with
  `last_now`, current `reservations`, and per-identity `generations`; it
  continues to read the legacy schema-version-1 `registry` checkpoint and
  rewrites it as version 2 on recovery.
- Generation floors are preserved independently of current reservations, so a
  released reservation or one removed during expired-record reconciliation
  cannot allow a later non-monotonic generation to be reserved.
- Current reservations are bounded by registration count and encoded bytes.
  Expired reservations are removed during restart reconciliation; released
  reservations are removed by the listener authority while their generation
  floors remain durable.
- Restart reconciliation requires exact live process and listener observations.
  Restored registrations are demoted to reserved, and persisted readiness is
  never trusted. Fresh evidence is required before routing resumes.
- Missing live services are quarantined, expired services are dropped, and the
  reconciliation IDs remain in the checkpoint for diagnostics.
- Checkpoint decoding fails closed: malformed JSON, duplicate or unsupported
  fields, invalid values, and oversized input are rejected without creating
  recovery state or rewriting the checkpoint. Parsing also rejects boolean
  generation values, scalar reconciliation collections, duplicate
  reconciliation IDs, and overlapping restore, quarantine, and expiry
  outcomes.

## Rejected alternatives

- Publish every backend port directly and make clients remember them.
- Treat a persisted committed listener as ready after restart.
- Put load balancing, service lifecycle, and capability behavior inside the
  gateway.
- Permit the stable gateway address to collide with an internal listener.
- Serialize all requests through one execution lane.
- Add a second backend registry beside the listener authority.

## Deferred work

This foundation does not bind the stable socket, proxy HTTP or WebSocket
streams, authenticate callers, issue TLS certificates, enforce quotas, or
transfer large artifacts. Those adapters come next and must preserve
backpressure, cancellation, streaming, receipts, and the owning service's full
semantics. Non-loopback publication remains an explicit later capability.

## Verification

Focused shared-ingress tests prove stable discovery and routing, atomic
persistence, version-1 read/version-2 rewrite, generation-floor retention
after release or expiry, public/internal port collision rejection, expiry
removal, fail-closed malformed and oversized checkpoint handling, conservative
restart demotion, fresh readiness recommit, quarantine of missing live
services, strict schema parsing, and disjoint reconciliation outcomes.
