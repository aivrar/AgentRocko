# ADR 0029: Authenticated single-listener remote ingress

Date: 2026-08-28

Status: accepted and qualified in source and isolated wheel; live external
certificate/host qualification and portable rebuild deferred

## Context

Agent Rocko must be usable as a server by Codex and independent applications,
not only by Rocko chat or a GUI. It must still expose one public port, preserve
private worker addresses, apply the same application-service semantics to
direct and remote callers, and stop every owned process through the existing
distro authority. The boundary needs real authentication, revocation, quotas,
replay defense, streaming, and audit rather than treating loopback or a secret
page value as remote security.

The project rules also prohibit precarious "voodoo" implementations. A custom
WebSocket protocol stack would add framing, extension, proxy, close, and
backpressure risk without a demonstrated bidirectional need.

## Decision

### One authenticated native API

The existing `ThreadingHTTPServer` remains the single AR listener. Native
remote routes are `/api/v1/...` and project
`ApplicationServiceHttpRequest` into the same frozen
`ApplicationServiceRegistry` used in process. No second server, port, handler
implementation, lifecycle owner, or scheduler is introduced.

The original local `/api/...` routes remain loopback compatibility paths. They
are disabled when the listener is published through direct TLS or an
authenticated trusted reverse proxy. Public clients never receive a private
worker address.

`system.health` and exact-confirmation `system.shutdown` are concrete core
bindings. Shutdown invokes the existing `DistroRuntimeComposition` cleanup,
returns its receipt, then closes this listener. It does not create a second
kill mechanism.

### Durable scoped credentials and request admission

`RemoteIngressAuthority` owns a bounded SQLite credential/admission database.
`agent-rocko remote-client issue` returns a 256-bit bearer token exactly once.
Only its SHA-256 digest is stored. List output is secret-free; revocation is
durable and idempotent. Credential metadata includes exact principal, sorted
scopes, optional expiry, and per-window request/byte plus live concurrency
ceilings. Strict packaged defaults live in
`config/product/remote-ingress.json`.

Each request requires a bearer token, unique request ID, bounded timestamp, and
optional bounded timeout. The exact credential/request identity, method, path,
and body digest are persisted before invocation. Same-input replay and changed-
input identity reuse both fail after restart. Fixed usage windows survive
restart; live concurrency is process-scoped and released in `finally`.
Duplicate security headers, chunked request bodies, missing or stale headers,
wrong versions, oversize bodies, invalid JSON, revoked/expired tokens, missing
scopes, rate/byte/concurrency exhaustion, and unknown routes fail with bounded
public errors. Unexpected failures return no internal detail.

### Transport protection

Loopback HTTP is the safe default. Non-loopback bind requires the authenticated
service composition and a caller-supplied TLS server context. The CLI accepts
an explicit certificate/key pair, sets TLS 1.2 as the minimum, and wraps the
same listener.

Alternatively, AR remains loopback-bound behind a trusted TLS reverse proxy.
The proxy must prove the boundary with a separately hashed process-secret
header and forwarded HTTPS assertion; both are accepted only from loopback.
Client bearer authentication is still required. No proxy or client secret is
logged.

### Streaming choice

Capabilities bind an explicit streaming handler separately from their
immediate handler. Events have contiguous positive sequence, typed bounded
data, an event-count bound, and one cumulative response-byte bound. Deadline,
cancellation, disconnect, sequence gaps, invalid events, and oversized streams
fail closed.

The native HTTP adapter emits these events as flushed server-sent events and a
terminal `response.completed` or `response.failed`. Flush-based socket writes
provide backpressure without an unbounded queue; disconnect raises the request
cancellation signal.

HTTPS + SSE is the stable base streaming transport. A standards-library
WebSocket upgrade may be added on this same listener only for a demonstrated
bidirectional workflow. AR does not hand-code WebSocket framing merely to claim
a feature.

### Compatibility claims

OpenAI and donor compatibility translators are deliberately coupled to their
real model/creator bindings and fixture tests. The ingress does not claim
semantic compatibility because it can create a route with a familiar name.
Those projections are completed with their capability transfers and API
package, without another port.

## Qualification

The final focused application-service/ingress/CLI/packaging gate passed 103
tests in 16.72 seconds. It includes direct and HTTP semantic equivalence,
scope denial, durable replay/conflict fencing, revocation/expiry, timestamp,
rate/byte/concurrency enforcement, trusted-proxy proof, same-listener routing,
direct TLS socket wrapping, native health, confirmed whole-product shutdown,
ordered SSE, disconnect failure, strict configuration, JSON Schemas, CLI
issue/list/revoke, and secret exclusion.

The complete source suite immediately before the final TLS-wrap test addition
passed 1,599 tests with six expected skips in 153.92 seconds. The added test
then passed in the 103-test focused gate; production source did not change
between those gates. Ruff is clean across `src`, `tests`, `agent_rocko`, and
`packaging`; Python compilation and all 114 active JSON files pass.

Fresh wheel
`build/wheel-remote-ingress-20260828-1944/agent_rocko-0.1.0-py3-none-any.whl`
is 849,395 bytes with SHA-256
`9D868BF751AAFC6C142C359900C606D8DF9AB1070C82B61C934FAC3C82970425`.
It passed an isolated no-venv target install, loaded the packaged ingress
configuration, and composed the core product services. Canonical evidence is
`docs/qualification/2026-08-28-remote-ingress.json`.

No visual UI, GPU, local model, provider credential, external network host,
live certificate, second public port, second Python, venv, donor mutation, or
portable-rootfs rebuild was used. Direct TLS configuration/socket wrapping is
source-qualified; a real operator certificate and remote host remain a bounded
external qualification procedure in
`docs/foundation/remote-ingress-operations.md`.

## Consequences

AR now has a secure native server boundary an independent application can use
without Rocko chat or the GUI. Actual model and creator services still appear
unavailable until their explicit runtime bindings are transferred; the catalog
does not lie about them.

The next pre-UI area normalizes operations, jobs, events, artifacts, errors,
generation/cursor replay, and project/job documents. It will extend this same
ingress with reconnectable state and large-artifact descriptors. Compatibility
and generated client work remain attached to the real service and API areas,
not a reason to reopen another listener.
