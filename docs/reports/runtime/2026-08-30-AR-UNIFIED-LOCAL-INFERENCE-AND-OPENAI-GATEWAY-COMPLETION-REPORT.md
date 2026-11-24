# Agent Rocko unified local inference and OpenAI gateway completion report

Date: 2026-08-30

## Outcome

Agent Rocko now has one bounded local-inference path from configured private
model workers through the shared application-service registry and the same
single public listener. The public compatibility surface is deliberately a
thin wire projection, not another server, model manager, Python runtime, venv,
or lifecycle authority.

The implemented public subset is:

- `GET /v1/models`
- `POST /v1/chat/completions`

Both routes use the existing Agent Rocko listener (production port `10190`),
Bearer credentials, scopes, quotas, concurrency limits, deadlines,
cancellation, durable model idempotency, safe errors, and ingress audit.
Private model-worker endpoints and ports are never returned.

## Unified model routing

- `agent-rocko.default` selects the canonical harness route.
- Dynamic entries use the exact configured `route_ref`; an unknown ID is a
  `404` and never falls back to the canonical route.
- `models.catalog` is the shared frontend-neutral discovery capability and
  requires `models:invoke`, not lifecycle-management authority.
- Dynamic catalog reads use a bounded published-route snapshot and do not
  serially health-probe every worker. Invocation retains the authoritative
  lifecycle/health checks.
- Fleet invocation keeps durable replay, changed-input conflict, indeterminate
  attempt fencing, route capacity, cancellation, and exact release behavior.

## Compatibility behavior

- Standard `Authorization: Bearer ...` is accepted without requiring the
  native timestamp/request headers.
- A fresh transport `X-Request-Id` is separate from the durable inference
  identity. Streamed responses publish that ID before the first SSE byte.
- `Idempotency-Key`, `X-Client-Request-Id`, and body `idempotency_key` must
  agree when combined. The durable identity is isolated by authenticated
  principal and optional `X-Agent-Rocko-Session-Id` partition.
- Missing idempotency identity creates an independent attempt; retrying the
  same principal/partition/key preserves the same durable identity so the
  harness or fleet ledger can replay or reject changed input.
- Duplicate authorization, idempotency, client-request, session, content,
  length, transfer, proxy, and related security headers fail closed.
- The raw compatibility body is capped at the downstream model provider's
  `1 MiB` request limit. Agent Rocko also serializes the exact normalized
  provider request before inference dispatch and rejects an overflow as `413`.
  This prevents a caller from forcing large late copies and provider work.
- Supported chat content is deliberately strict: bounded string messages for
  system/user/assistant/tool roles, one choice, bounded output tokens and
  temperature, text or `json_object` response format, and non-strict function
  tools. Unsupported or lossy inputs are rejected rather than ignored.
- Finish reasons are truthful. Only `stop`, length aliases, `content_filter`,
  and actual tool calls are mapped. Unknown or tool-incoherent reasons are a
  `502`; legacy `function_call` is normalized to `tool_calls` only when actual
  tool calls exist.
- Non-stream responses preserve the selected public model ID and omit unknown
  usage rather than fabricating counters.
- Streams use invariant completion ID/model/created fields, bounded content
  deltas, optional usage, one terminal finish chunk, and exactly one
  `data: [DONE]`. Tool-only streams are supported. Completed replay is
  re-chunked without a second provider call.
- Streamed content is hash-checked against the terminal model result. Semantic
  failure after the first byte emits a safe error and terminates the stream.
- A live receiver disconnect sets cancellation, releases registry and ingress
  capacity, records `capability.stream.rejected` with
  `capability.stream_disconnected`, records ingress `499/disconnected`, closes
  quietly at the HTTP handler, and does not leave a server thread behind.
- `401` compatibility responses carry a Bearer `WWW-Authenticate` challenge.
- Wrong GET/POST use of either recognized compatibility route returns `405`;
  arbitrary `/v1/*` routes remain unavailable.

The published JSON Schema is
`contracts/product/openai-compatibility-v1.schema.json`. It covers the actual
model list, accepted request subset, completion, chunk, and error shapes. Its
role/tool combinations, tool bounds, and finish-reason vocabulary are aligned
to runtime behavior and actual wire responses are validated against it.

Reference semantics were checked against the official OpenAI documentation:

- <https://platform.openai.com/docs/api-reference/authentication>
- <https://platform.openai.com/docs/api-reference/models/object>
- <https://developers.openai.com/api/reference/resources/chat>

## Verification evidence

Focused foreground verification completed without a model, GPU, WSL distro,
compiler, browser, or external daemon:

- 44 passing tests across compatibility, application services, harness
  bindings, generated API contracts, and the exact runtime shutdown case.
- 5 passing inference-fleet/product-state tests covering durable replay,
  capacity release, release races, lifecycle log failure, and private-route
  redaction.
- Ruff passed for every affected Python source and test file.
- The generated OpenAPI document and API manifest were regenerated; the
  compatibility schema is manifest-listed.
- A live in-process listener test proved streamed request correlation, exact
  SSE termination, duplicate-header rejection, real TCP disconnect
  cancellation, dual-layer audit, one-concurrent-admission release, and bounded
  listener/thread teardown.
- The installed official OpenAI Python client listed models, completed a
  non-stream chat request, and consumed a streamed chat request through that
  same in-process Agent Rocko listener; its client was explicitly closed.
- The post-test survivor audit found no owned `python`, `pytest`, WSL VM,
  `vmmem`, model worker, `cmake`, or `ninja` process. Two low-use Python servers
  belonged to separate Codex sessions and were deliberately not disturbed.

## Explicit remaining limits

- This checkpoint implements the Chat Completions subset only. It does not
  claim `/v1/responses`, embeddings, audio, images, batches, or arbitrary
  OpenAI endpoints.
- No real GPU model was loaded for this transport change because deterministic
  fake-route tests proved the adaptation without spending GPU or risking a
  process leak. The user has now given Agent Rocko full GPU priority and paused
  the separate `research_llama` work. One bounded real-model, same-port proof
  may now be run when it is the next material qualification.
- The post-check saw GPU 1 (RTX 3090) idle with about 24.3 GB free and GPU 0
  (RTX 3060) with about 10.4 GB free but nonzero use. Source-mode product doctor
  also showed that optional-component state and the global resource
  configuration are not attached in this source run, while the development
  interpreter is Python 3.13.11 and the distro target is Python 3.14.7. Starting
  a model directly from this shell would therefore bypass the installed
  component/H2 authorities and would not prove the intended distro path. No
  model was launched; qualify through the installed/direct-Python composition
  after those authorities are present.
- GPU priority does not waive H2 admission, exact PID/process-start ownership,
  bounded waits, unconditional cleanup, lease release, or survivor checks.
- The four donor applications' remaining UI work is still out of scope for
  this checkpoint. No UI was added.
- This is a source-foundation checkpoint. The portable Linux distribution and
  Windows launch envelope were not rebuilt in this operation, so existing
  artifacts under `build/portable` must not be represented as containing this
  newest gateway code until the normal bounded packaging/promotion cycle runs.
- The public Responses API should be considered separately before claiming
  drop-in compatibility with clients that require it, including some Codex
  provider configurations.

## Governing continuation

Continue from the shared application-service and private-worker authorities.
Do not introduce a proxy model server, second listener, second Python, default
venv, raw worker endpoint, duplicate model lifecycle, or UI-local backend.
Never create a goal unless the user explicitly asks. Before a real model or
GPU qualification, inspect capacity and competing processes; capture exact
ownership; clean up in `finally`; and prove no owned survivor remains.
