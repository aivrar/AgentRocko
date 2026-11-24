# Remote ingress operations and security contract

## Scope

Agent Rocko has one listener. The native remote API is `/api/v1/...` on that
listener and invokes the same `ApplicationServiceRegistry` handlers as trusted
in-process callers. Private worker listeners are never returned to clients.
The old `/api/...` donor/local projection routes remain loopback compatibility
paths only; direct-TLS and trusted-proxy publication disables them.

This boundary owns client authentication, revocation, request replay fencing,
request/byte/concurrency limits, transport protection, and ingress audit. It
does not become a second operation, job, lifecycle, resource, artifact, or
completion authority.

## Client credentials

Issue a least-privilege client from the installed product environment:

```text
agent-rocko remote-client issue --credential-id codex.one --principal-id codex-one --scope capabilities:read --scope system:read
```

The JSON response contains `bearer_token` exactly once. AR persists only its
SHA-256 digest; the 256-bit random token is not written to the credential
database or logs. Store the returned token in the calling application's secret
store. Do not pass it as a command-line flag.

Secret-free metadata and revocation are explicit:

```text
agent-rocko remote-client list
agent-rocko remote-client revoke codex.one
```

Issuance optionally accepts `--expires-seconds`, `--requests-per-minute`,
`--request-bytes-per-minute`, and `--max-concurrent`. Defaults come from the
strict packaged `config/product/remote-ingress.json`. Revocation is durable and
idempotent. It prevents new admissions; already-admitted work follows its
owning operation's cancellation policy rather than being silently killed.

## Request contract

Every native v1 request supplies:

- `Authorization: Bearer <one-time-issued-token>`;
- a new bounded `X-Agent-Rocko-Request-Id`;
- `X-Agent-Rocko-Timestamp-Ns` within the configured clock-skew window; and
- optional `X-Agent-Rocko-Timeout-Ms` within policy.

JSON bodies use `Content-Type: application/json`. Chunked request transfer and
duplicate security-sensitive headers fail closed. The exact credential,
request ID, method, path, and body digest are fenced durably. Reusing the same
request identity is rejected after process restart; changing its method, path,
or body is an explicit identity conflict. A client timeout therefore remains
unknown until the owning operation/status API is inspected—it is not a reason
to duplicate an effect.

The client can start with authenticated discovery:

```text
GET /api/v1/capabilities?include_unavailable=false
```

Discovery reports each capability's dynamic status and an `authorized` field
separately. Seeing an installable capability does not grant its invoke scope.
Core health is `GET /api/v1/system/health`. Whole-product shutdown is
`POST /api/v1/system/shutdown`, requires the `system:shutdown` scope and exact
JSON `{"confirmation":"shutdown-agent-rocko"}`, executes the existing distro
cleanup authority, returns its receipt, and then closes the listener.

## Streaming

A capability that declares and binds streaming accepts
`Accept: text/event-stream`. AR emits ordered SSE records with numeric `id`, a
typed `event`, and one bounded JSON `data` object, followed by
`response.completed` or `response.failed`. Each write is flushed, so the socket
provides backpressure rather than an unbounded memory queue. Disconnect sets
the request cancellation signal and produces no fake success.

HTTPS + SSE is the base incremental transport. AR does not contain a fragile
hand-written WebSocket implementation. A future standards-library WebSocket
upgrade may use this same listener only when a demonstrated bidirectional
workflow needs it; it may not introduce another public port or business path.

## Publication modes

The safe default is loopback HTTP. It still requires bearer authentication for
native v1 routes, while the local compatibility projection remains available
to the packaged shell.

Direct network publication requires an operator-supplied certificate and key:

```text
agent-rocko serve --checkpoint /var/lib/agent-rocko/repository-slice.json --host 0.0.0.0 --port 10190 --tls-cert /path/fullchain.pem --tls-key /path/private-key.pem
```

The server constructs a TLS-server context with TLS 1.2 as its minimum and
wraps the same AR listener. A non-loopback bind without direct TLS and the
authenticated service composition is rejected before serving.

A trusted reverse proxy may terminate TLS while AR stays on loopback:

```text
AR_TRUSTED_PROXY_TOKEN=<secret-from-a-secret-store> agent-rocko serve --checkpoint /var/lib/agent-rocko/repository-slice.json --trusted-reverse-proxy
```

The proxy must route only `/api/v1/...`, set `X-Forwarded-Proto: https`, replace
(not append) `X-Agent-Rocko-Proxy-Authorization: Bearer <proxy-token>`, remove
client-supplied copies of both headers, and connect from loopback. AR stores
only the proxy-token hash in memory for the process lifetime. Missing or wrong
proxy proof, forwarded cleartext, or a non-loopback proxy peer fails closed.

## Audit and protected data

Credential issue/revoke, request admission/rejection/completion, capability
start/reject/failure/completion, identities, method/path, sizes, status, and
duration project into the bounded operation log. Bearer tokens, proxy tokens,
authorization headers, bodies, prompts, results, and private worker locations
do not.

The current remote boundary publishes native application services. OpenAI and
donor compatibility response translators are deliberately added only with the
corresponding real model/creator bindings and contract fixtures; a route name
alone must not pretend semantic compatibility. Large authorized artifact data
paths, event replay, and reconnectable operation streams are completed by the
subsequent operation/artifact/observability areas on this same ingress.
