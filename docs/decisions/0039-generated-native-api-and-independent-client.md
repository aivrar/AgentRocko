# ADR 0039: generated native API and independent client

## Status

Accepted for the pre-UI backend on 2026-08-29. Qualified with limits: the
versioned OpenAPI document, schema manifest, bounded examples, authenticated
contract service, standard-library client/CLI, SSE handling, durable operation
replay, and verified ranged artifact transfer are implemented. Two example
routes remain explicitly dependent on future qualified harness/model bindings.

## Context

Agent Rocko must be usable as an AI server, not only through its own harness or
future GUI. Codex, another application, or a small script must be able to find
and invoke installed authorized capabilities through the one AR ingress. A
separate handwritten API description would drift from direct application
services and encourage donor-specific bridges, ports, or lossy field mappings.

Remote clients also need to survive disconnects. A transient event stream is
not durable history, and returning artifact metadata without a way to fetch the
verified bytes is incomplete.

## Decision

`api_contracts.py` generates OpenAPI 3.1 from the same strict
`ApplicationServiceDefinition` values loaded by the registry and HTTP ingress.
Routes, methods, scopes, limits, operation modes, cancellation/idempotency/dry-
run declarations, and event support therefore have one source. The generator
adds only common transport envelopes and bounded examples; it does not invent
runtime availability. Live discovery remains the authority for whether a
binding is installed, ready, authorized, and qualified.

The generated package consists of:

- `agent-rocko-openapi-v1.json`;
- `agent-rocko-api-manifest-v1.json`, including exact size/SHA-256 for every
  public product schema;
- `api-examples-v1.json`, validated against the real route catalog;
- the versioned product JSON Schemas referenced by the manifest.

Generation is deterministic and source tests compare regenerated semantic JSON
with the shipped files. The examples cover authentication/discovery, chat,
inference, operations/events, TTS, Omni, ComfyUI, VME, artifacts/ranges,
components, resources/observability, cancellation, and shutdown. Examples say
`requires_qualified_binding` where the route exists but no production binding
is currently installed. Unsupported or lossy compatibility is never presented
as successful native execution.

`contracts.read` exposes manifest, OpenAPI, examples, and allowlisted schemas
through the same authenticated application-service registry and 10190 ingress.
Schema selection accepts manifest identities only; it cannot select a path.

`AgentRockoClient` is an independent standard-library client. It adds the
bearer token, fresh request identity/timestamp/deadline, bounded JSON handling,
safe errors, generic immediate invocation, SSE parsing and terminal receipts,
capability discovery, contract retrieval, generation/cursor operation replay,
terminal operation polling, capability-native cancellation, and ranged
artifact download. Plain HTTP is rejected for non-loopback origins; protected
remote use requires HTTPS. Tokens are omitted from representations and the CLI
uses `AR_API_TOKEN` by default.

`artifacts.content` reads at most 1 MiB of verified CAS content per request from
the same artifact authority used in process. The remote JSON projection uses
validated base64 with exact start/end/size/hash receipts. The client resumes a
partial file, validates every range identity and length, then verifies the
complete SHA-256 before atomic publication. A future binary transport may
remove base64 overhead without changing artifact or range semantics.

## Consequences

- Every installed authorized application-service route is generically usable
  without entering the AR harness or opening another port.
- Event streaming is an optimization; reconnect uses durable generation and
  cursor pages and handles replacement snapshots.
- The client does not silently map a native payload to an incomplete OpenAI,
  MCP, ACP, or donor shape. Callers may always use the native route.
- Generic OpenAPI request bodies remain capability-native objects because some
  services contain multiple action shapes. Exact product subdocument schemas
  and bounded examples are in the manifest; future per-action schema references
  can tighten the document without creating a second route catalog.
- Base64 artifact ranges trade transport efficiency for a simple bounded JSON
  contract today. This is a declared limit, not hidden as optimal performance.

## Excluded alternatives

- A second API server, gateway port, Python, venv, or lifecycle authority.
- Publishing donor private routes or worker credentials.
- Treating live SSE delivery as durable operation history.
- Following arbitrary schema names or caller filesystem paths.
- Embedding a credential in generated documentation or client output.
- Silently discarding unsupported compatibility fields.
