# Agent Rocko generic Omni application-boundary closure

Date: 2026-08-30

Status: source-qualified and production-composed; representative weighted
engine/variant qualification remains separate.

## Outcome

The generic Omni private-worker lifecycle was already production-composed, but
its `invoke` surface was reachable only below the public application boundary.
That gap is now closed through the existing `omni.generate` capability and the
same `OmniPrivateWorkerManager` used by `omni.manage`. No donor gateway, second
listener, second Python, default venv, duplicate artifact store, or duplicate
operation authority was introduced.

The boundary covers 29 supported modes across ten transferred engines. Moshi
remains explicitly unsupported because the retained worker has no qualified
full-duplex stream. Audio Lab `generate_ranked` remains explicitly unsupported
because its donor fan-out/CLAP gateway orchestration was intentionally retired.

## Public contract

Generic calls bind these identities:

- engine ID;
- exact managed worker ID;
- closed engine mode;
- caller-owned durable operation ID;
- bounded idempotency key;
- private invocation ID derived by AR;
- optional private-stream choice and a timeout within `(0, 7200]`.

`schema`, `status`, and `dry_run` are weight-free. `generate` requires the exact
worker to already report loaded. Completed replay returns the durable result
without repeating inference. An ambiguous attempt is never repeated. Generic
workers do not retain a recoverable private output file, so `recover` reports
that truth. `cancel` takes its exact worker/invocation identity only from the
owned durable operation.

## Artifact and privacy boundary

Public media input uses immutable artifact IDs. Private base64 fields, routes,
hosts, ports, URLs, paths, tokens, and worker credentials are rejected.
Artifacts are integrity-checked, media-type checked, bounded to 20 MiB each,
and cumulatively checked against the 32 MiB private request envelope before
materialization. The already-verified manifest is streamed without a second
hash pass.

Private audio output must be valid base64 and carry a RIFF/WAVE signature.
Private latent output is decoded but is never deserialized at public ingress.
At most 16 binary outputs are accepted; each is bounded to 48 MiB. Every output
is imported into the common content-addressed artifact store, linked to all
input artifacts, and referenced to the durable operation. Raw base64, private
paths/URLs, private errors, request echoes, and prompt echoes in worker metadata
are removed before a result is persisted or returned. The final public result
is bounded to 8 MiB.

## Truthful readiness

A loaded generic worker makes `omni.generate` request-capable but leaves the
capability `degraded`, `unqualified`, and partial. This boundary proves the AR
adaptation, not optional dependency installation, weight availability,
representative inference, perceptual quality, or every engine/variant.
MiniMax retains its independently qualified adapter and behavior.

## Files and generated contracts

- `src/agent_rocko/omni_generic_generation.py`
- `src/agent_rocko/omni_application_services.py`
- `src/agent_rocko/cli.py`
- `contracts/product/omni-application-operation.schema.json`
- `config/product/application-services.json`
- `config/product/api-examples-v1.json`
- generated OpenAPI and API manifest under `contracts/product`
- `tests/foundation/test_omni_application_services.py`
- `tests/foundation/test_api_contracts.py`
- Omni foundation and handoff documentation

## Verification

Focused non-weight evidence passed:

- 15 Omni application-service tests;
- 7 generic private-worker boundary tests;
- 11 Omni source-transfer/catalog tests;
- 7 generated API-contract tests;
- 30 application-catalog/idempotency tests;
- 30 CLI tests;
- 1 creative CPU convergence test.

Total: 101 focused tests passed. Ruff check passed on the changed Python and
test files. The OpenAPI and manifest were regenerated deterministically from
the 45-capability/45-path catalog and 40-example package.

No UI work, model download, model load, GPU execution, public-port addition,
venv creation, portable rebuild, donor daemon, or distro promotion occurred.

## Remaining gate

Qualify optional dependency/model packs and representative weighted execution
one engine/variant at a time. Keep those receipts separate from this source and
application-boundary qualification; do not relabel source-transferred engines
as weighted merely because the public adapter is complete.
