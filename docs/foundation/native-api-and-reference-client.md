# Native API and independent reference client

## One address and one semantic model

The native API is the authenticated `/api/v1` projection on the existing Agent
Rocko ingress, normally `http://127.0.0.1:10190`. Direct application callers,
the future GUI, CLI automation, MCP/ACP/OpenAI compatibility, and independent
programs must converge on the same application-service definitions and owning
authorities. Different wire formats may exist only as explicit projections;
they cannot invent a second lifecycle or silently drop native fields.

## Generated contract package

Build-time generation uses:

```text
agent-rocko-api-contracts --output-root contracts/product
```

The stable outputs are:

- `contracts/product/agent-rocko-openapi-v1.json`;
- `contracts/product/agent-rocko-api-manifest-v1.json`;
- `config/product/api-examples-v1.json`;
- all manifest-listed `contracts/product/*.schema.json` files.

The OpenAPI paths are produced from `config/product/application-services.json`,
which is also loaded by the application registry and ingress. Source tests
regenerate and compare the document, resolve every example against that route
catalog, validate the example/manifest schemas, and verify every schema hash.
Do not hand-edit the generated OpenAPI or manifest.

The manifest's OpenAPI and examples `size_bytes` and `sha256` fields describe
their parsed values serialized as Agent Rocko canonical UTF-8 JSON: sorted
keys, compact separators, ASCII escapes, finite numbers, and no terminal
newline. Generated OpenAPI and manifest files add one terminal LF for ordinary
text-file hygiene; that byte is intentionally outside the logical document
digest. Manifest-listed schema entries instead hash the exact stored schema
file bytes. Tests lock both rules so a presentation byte cannot be mistaken
for stale contract content.

Live availability is not baked into OpenAPI. Call `capabilities.discover` and
inspect `status`, `authorized`, and `confidence_grade`. A declared route with no
installed binding returns unavailable; it does not pretend a model or engine is
ready.

## Contract discovery

With a credential containing `contracts:read`, the payloads are GET query
fields on `/api/v1/contracts`:

```json
{"action":"manifest"}
```

```json
{"action":"openapi"}
```

```json
{"action":"examples"}
```

```json
{"action":"schema","schema_id":"artifact-range.schema.json"}
```

Only schema IDs in the generated manifest are readable.

## Reference CLI

The client has no dependency outside the AR Python standard library. Put the
issued token in the environment rather than command history:

```text
export AR_API_TOKEN='issued-token'
agent-rocko-client discover
agent-rocko-client contracts manifest
agent-rocko-client invoke GET /api/v1/components --query action=first_run
agent-rocko-client stream GET /api/v1/operations/operation-1 --query after_cursor=0
agent-rocko-client operation operation-1 --after-cursor 0
agent-rocko-client cancel /api/v1/comfy/workflows operation-1
agent-rocko-client download sha256:... ./result.bin
```

For a protected non-loopback deployment, pass an HTTPS origin with `--url`.
The client rejects plain HTTP to a non-loopback host.

## Python client

```python
from agent_rocko.reference_client import AgentRockoClient

client = AgentRockoClient(token)
catalog = client.discover()
result = client.invoke(
    "GET",
    "/api/v1/observability",
    query={"action": "trace", "identity_name": "operation_id",
           "identity_value": "operation-1", "after_sequence": 0, "limit": 100},
)
replay = client.replay_operation("operation-1", after_cursor=0)
```

`stream()` parses ordered SSE events. `collect_stream()` requires a terminal
`response.completed` or `response.failed` receipt. `replay_operation()` uses
the durable generation and next cursor, accepts replacement snapshots after a
generation mismatch, and bounds pages. `wait_operation()` polls the normalized
snapshot until completed, failed, or cancelled.

Cancellation remains capability-native for sources without a lossless
installed mapping. `operations.control` now exposes exact owner-checked cancel
for five explicitly registered source authorities and returns a durable
idempotency receipt. It rejects every unregistered source rather than guessing.
`cancel_native(path, operation_id)` remains available for specialized native
surfaces and never guesses extra revision or command fields.

## Artifact range download

`artifacts.read` returns the verified manifest and transfer descriptor.
`artifacts.content` retains the bounded JSON/base64 form for small or generic
application-service callers. The same authenticated content route switches to
native binary delivery when the request supplies `Accept:
application/octet-stream` or a standard `Range` header. Binary responses are
streamed from the verified CAS with `ETag`, `Accept-Ranges`, exact
`Content-Length`, and `Content-Range` for partial responses; they are never
loaded as one response body.

The client prefers binary ranges, resumes a `.part` file, verifies every range
shape, total size, final SHA-256, and then atomically publishes the destination.
A differing existing destination is preserved unless overwrite is explicit.
The JSON path remains an explicit compatibility fallback and shares the same
artifact identity and authorization authority.

## Compatibility rule

Native application-service payloads are authoritative. If an OpenAI, MCP, ACP,
or donor compatibility surface cannot represent a field or lifecycle exactly,
it must reject the mapping or direct the caller to the native contract. It must
not silently weaken consent, idempotency, revision, artifact, placement,
resource, cancellation, or shutdown semantics.
