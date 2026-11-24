# Narrow normalized operation and resource control

Date: 2026-08-30

Status: implemented and focused-test-qualified; final combined API package
regeneration follows concurrent browser capability integration.

## Outcome

Agent Rocko now binds the two previously declared but unbound foundation
capabilities without inventing a generic transition table:

- `operations.control` accepts only `cancel` for one exact operation;
- `resources.control` accepts only non-forced `release` for one exact H2 lease.

These are AR-owned application-service adapters over the real specialized
authorities. They create no listener, process, scheduler, Python environment,
or competing lifecycle owner.

## Operation control boundary

The route binds `operation_id` exactly. The body must contain only
`action: cancel` and a bounded `idempotency_key`. Before any effect, the
service resolves the exact operation, requires its owner to equal the caller,
requires its declared source authority to have an explicit adapter, checks
request cancellation/deadline, invokes the existing typed native cancellation
handler, rereads the projection, and records the resulting source revision.

Production composition registers only these proven mappings:

| Product source authority | Existing native capability |
|---|---|
| `comfy.workflow` | `comfy.workflows` |
| `media.finish` | `media.finish` |
| `vme.render` | `vme.render` |
| `omni.application_operation` | `omni.generate` with the explicit qualified MiniMax engine ID |
| `tts.application_operation` | `tts.synthesize` |

VME audio, media-audio, durable harness graphs, orchestrator chat requests, and
future sources retain native controls until they have a lossless exact adapter.
Unknown or unregistered sources fail closed. The directory never inspects
runtime-private maps or guesses a source from an ID. Terminal operations return
an `already_terminal` receipt without repeating the native effect.

## Resource control boundary

Resource release requires the exact lease ID, fencing token, current AR
instance ID, owning operation ID, bounded reason, and idempotency key. The
existing `GlobalResourceBroker` revalidates those coordinates plus status,
active process bindings, and active activity bindings in its own durable
transaction. Forced revocation, drain, reservation, admission, renewal,
quotas, and placement are not exposed through this normalized route. A missing
H2 broker leaves `resources.control` honestly unbound while operation control
remains available.

## Durable idempotency receipt

`DurableControlReceiptStore` is a bounded SQLite ledger, not a lifecycle
authority. Its key is `(capability_id, principal_id, idempotency_key)` and it
hash-binds the normalized command. Rebinding a key is rejected. A completed
receipt records caller, target, action, source authority, accepted versus
already-terminal outcome, and the real authority's state and revision.

At most 100,000 rows and 16 KiB per receipt are accepted. Paths reject
symlinks; SQLite uses full synchronous durability; stored JSON is size- and
SHA-256-verified. A crash can leave a pending row; retry is safe because the
only mounted effects are natively idempotent cancel and release. A fixed
64-lock stripe set prevents duplicate same-process execution without retaining
an unbounded lock per caller key.

## Catalog truth and verification

The catalog no longer claims broad operation transitions or resource drain,
reservation, quota, and placement controls. Resource control advertises only
immediate idempotent release and no dry-run or request-cancellation support.
The cancellation example now documents exact route identity, ownership,
adapter, and receipt gates.

Focused tests cover ownership, explicit adapter selection, unregistered-source
rejection, terminal no-op cancellation, replay across store reopen,
idempotency conflict, fenced release, wrong-instance/fence rejection, receipt
tamper detection, native error preservation, catalog/OpenAPI consistency, and
top-level serve composition. No UI, models, GPUs, or downloads were used.

