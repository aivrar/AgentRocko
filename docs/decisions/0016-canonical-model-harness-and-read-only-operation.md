# ADR 0016: Canonical model harness and first read-only durable operation

Date: 2026-08-27

Status: accepted and initially implemented

## Context

AR already had strong pure authorities for conversation, operations,
assignments, evidence, receipts, verification, review, steering, cancellation,
and checkpoints. It did not have one real model-execution path joining those
authorities. Ordinary chat and durable work could therefore drift into separate
transcripts, provider semantics, completion rules, or recovery behavior.

TQ remains behavior and failure-case evidence, but bulk-copying its accumulated
runtime would also copy split authorities, local pools, compatibility layers,
and incidental complexity. AR needs one narrow production composition before
multi-agent breadth, creator concurrency, or self-building writes.

## Decision

AR owns one hash-linked canonical harness event authority in SQLite. It uses
rollback journaling, full synchronous durability, immediate write transactions,
strict bounded JSON, command idempotency, per-stream contiguous sequence and
hash chains, and no database transaction across a provider wait. JSONL remains
the bounded diagnostic projection from ADR 0013; it is not canonical harness
state.

An OS-released, per-stream execution lease prevents two threads or processes
from dispatching the same session or operation concurrently. The lock is held
across the provider wait without holding a SQLite transaction. Control intent
is committed before its cancellation signal becomes observable, and terminal
completion closes the in-process control boundary before the completion event,
preventing a stale pause/steer/cancel race from appending after completion.

`project_harness_context` is the only event-to-model context projector for this
slice. It deterministically projects session and operation events, pins system,
objective, user, and steering semantics, retains recent optional context within
a byte budget, and emits an explicit loss receipt when bounded projection omits
canonical messages. It refuses silent loss when pinned context cannot fit.

`OpenAICompatibleModelAdapter` is the first provider-neutral transport. It uses
only the standard library, supports strict non-streaming JSON and streaming SSE,
normalizes provider/model/privacy/usage/latency/time-to-first-token/result-hash,
request/response byte, process-CPU, and available peak-RSS evidence; rejects
duplicate JSON keys, redirects, tool calls, oversized or
truncated responses, and remote plaintext HTTP. `local_only` routes cannot
fall through to remote hosts. Credentials are accepted only out of process
configuration and never enter result objects or canonical events.

`ModelHarnessRuntime` uses that same event and context path for:

- ordinary chat with durable input/result, streaming callbacks, idempotent
  replay, cancellation, and indeterminate-attempt refusal after restart;
- one explicitly started, read-only repository-analysis operation with bounded
  path inspection, immutable content-addressed inspection and output artifacts,
  actual artifact re-read/hash verification, exact evidence and receipt
  binding, a separately identified reviewer route, and completion only after an
  approved immutable review verdict;
- durable pause/resume, steering that interrupts and supersedes the active
  attempt before reprojection, cancellation, shutdown-wide cancellation, and
  late-result rejection;
- fail-closed restart handling when a worker or reviewer start has no terminal
  receipt. The runtime does not guess whether an ambiguous external model call
  executed.

Worker and reviewer routes must differ by endpoint or model. Merely giving the
same route two provider labels does not establish independent review.

The operation is deliberately read-only with respect to the inspected
repository. Its only writes are AR-owned canonical state, structured logs, and
immutable artifacts. Repository mutation, tools, shell execution, autonomous
self-edit, candidate application, and rollback remain later authority-gated
slices.

## Public ingress and configuration

The existing loopback ingress remains the one public port. It now accepts
backend-only routes for chat, SSE chat streaming, explicit repository analysis,
steer, pause, and cancel under `/api/harness/*`. The repository root is fixed by
server configuration and cannot be supplied by an HTTP caller. Harness
sessions must use the `agent_rocko` service identity. The existing HTML page was
not changed.

The live `agent-rocko serve` command enables the harness only when
`AR_ENABLE_MODEL_HARNESS` is explicitly true. It constructs both adapters and
the runtime from:

- `AR_HARNESS_WORKER_ENDPOINT`, `AR_HARNESS_WORKER_MODEL`, optional
  `AR_HARNESS_WORKER_PROVIDER_ID`, `AR_HARNESS_WORKER_PRIVACY`, and
  `AR_HARNESS_WORKER_API_KEY_ENV`;
- the corresponding `AR_HARNESS_REVIEWER_*` variables;
- `AR_HARNESS_MODEL_TIMEOUT_SECONDS`, `AR_STATE_ROOT`, `AR_LOG_ROOT`, and
  `AR_HARNESS_REPOSITORY_ROOT` (falling back to `AR_SOURCE_ROOT`).

The `*_API_KEY_ENV` values name a separate environment variable containing the
credential. The credential itself is not a CLI argument or durable config
field. No provider SDK, inference engine, model, second Python, or venv is added
to the lean base. Qualified vLLM, llama.cpp, LM Studio, or hosted-compatible
routes can implement the same adapter contract later.

Shutdown sets a runtime-wide cancellation signal and cancels every registered
durable operation. New calls are rejected once shutdown begins. The existing
portable supervisor and final distro containment boundary remain responsible
for killing any separately supervised engine processes.

## Logging and evidence

Every canonical command also emits a correlated
`harness.command.committed` structural record through `OperationDebugLog`,
including command identity and committed event receipts. Protected content and
credentials are redacted by ADR 0013 policy; the full bounded content remains
in the canonical SQLite authority. Model lifecycle records include exact route,
observed model, usage when available, latency, time to first token, failure,
review, completion, and durable correlation identities.

The initial golden behavior set proves ordinary chat and streaming, replay
without a second provider call, explicit Start, evidence/verification/review
ordering, rejected-review blocking, completed restart replay, ambiguous worker
and reviewer refusal, pause during work and review, continuation, steering
reprojection, cancellation, runtime shutdown, secret-safe logs, strict schemas,
fixed HTTP repository scope, and all harness actions through the shared port.
The maintained corpus and real-route benchmark requirements are recorded in
`docs/foundation/model-harness-golden-behaviors.md`.

## Consequences and remaining work

- Ordinary chat and durable work no longer need competing provider, transcript,
  or event paths.
- Canonical state is restartable and independently integrity-checkable.
- Provider result timing and token usage are recorded, but a representative
  real-model latency/resource/quality baseline and the broader H0 competitor
  benchmark corpus remain open. Deterministic fakes prove control semantics,
  not model quality.
- The H1 operation proves a real read-only composition. It does not yet prove
  evidence-bound repository writes or the self-build candidate transaction.
- Global DAG scheduling and atomic CPU/RAM/GPU/I/O admission remain H2 and are
  the next harness architecture dependency before broad concurrency.
- The promoted portable rootfs predates this source slice. Do not claim the
  harness is installed there until a deliberate rebuild and relocated
  qualification succeeds.
- ADR 0017 now adds canonical versioned role profiles, authority ceilings,
  progressive skill disclosure, exact skill/route/message receipts, and
  optional Codex/Grok CLI transports. Dynamic model-selected skills, executable
  tools, and broader role families remain later slices; they must extend that
  authority rather than bypass it.
- No UI work was performed. The user must be told before UI implementation.

## Verification

Focused tests cover the event store, schemas, provider adapter, context loss,
artifacts and repository inspection, runtime lifecycle/recovery/control,
environment bootstrap, shared HTTP/SSE ingress, CLI wiring, operation authority,
and package-root import coherence. The maintained broad Ruff and full pytest
gates remain required before closing the integration boundary. The closing
evidence is 123 focused passes with 2 platform skips, 1,170 full-suite passes
with 5 platform skips, and clean broad Ruff. One unpatched composition uses real
local HTTP/SSE worker and reviewer adapters through the shared ingress, then
reconstructs the runtime and proves receipt replay without another upstream
call.
