# AR inference-team existing-route lifecycle closure

Date: 2026-08-30

## Outcome

Agent Rocko now production-composes the reviewed inference-team lifecycle for
teams that adopt already configured model routes:

- `models.fleet?action=team_apply`
- `models.fleet?action=team_status`
- `models.fleet?action=team_release`

This is a durable owned-only transaction, not a donor alias and not a second
model-process authority. It creates and owns the logical team plus its role
capsules. It never claims ownership of, exposes, unloads, or stops an adopted
configured route.

New local route creation remains a separate explicit gap. That path still
needs one owner for optional-component locks, model selection, private-worker
generations, H2 leases, route publication, rollback, and release.

No UI, model download, model load, GPU execution, Python layout, virtual
environment, listener, or public-port change was made in this tranche.

## Implemented lifecycle

`src/agent_rocko/inference_team_adoption.py` provides the durable adoption
authority:

- accepts only a current `review_ready` plan whose exact semantic content
  matches its SHA-256;
- accepts only `adopt_existing_route` role bindings;
- rechecks all required product capabilities as request-ready immediately
  before effects;
- uses deterministic adoption, team, and capsule identities;
- persists bounded versioned records in SQLite under a process and thread lock;
- binds apply/release retries to exact idempotency keys;
- rejects principal drift on apply replay;
- creates role capsules and one logical team through the CEO graph fabric;
- compensates only effects created by the transaction;
- records incomplete rollback or release survivors instead of hiding them;
- joins expected state to current graph, configured-route, and capability
  evidence for read-only drift status;
- emits comprehensive lifecycle events through the operation debug log;
- performs no active route-health probe and includes no private endpoint.

`src/agent_rocko/durable_agent_graph.py` and
`src/agent_rocko/orchestrator_fabric.py` now have an explicit logical-team
delete event/command. Release removes the current team projection while the
hash-linked graph event history remains durable.

## Superseding operational route-execution closure

The logical adoption is now connected to model execution rather than merely
recording route names. Every adopted role capsule durably carries its exact
`model_route_ref`. `OrchestratorFabric` resolves that reference for ordinary
chat and again for each recursive worker/reviewer dispatch. Fixed
`model-route:worker` and `model-route:reviewer` references select the exact
canonical harness executors. Other references resolve only through the
singular `InferenceModelFleetManager` execution authority.

Dynamic resolution binds the current worker generation and configuration
SHA-256, requires active health, and obtains route capacity nonblockingly for
the exact invocation. Missing routes, generation/configuration drift,
unhealthy routes, full capacity, a missing resolver, or an invalid executor
fail closed. A route-bound capsule never substitutes the bootstrap worker or
reviewer. Existing unbound capsules keep their prior bootstrap behavior, and
older schema-v1 capsule snapshots without the optional field remain readable
as unbound.

The production CLI builds one resolver from the existing harness and optional
local fleet and injects it into the fabric. This adds no route registry,
private-endpoint exposure, worker owner, listener, Python, or process. Focused
route persistence/resolution, ordinary/recursive dispatch, drift/health/
nonblocking-capacity, no-fallback, and CLI-composition evidence passed 25
tests without loading a model or using a GPU.

`src/agent_rocko/component_application_services.py` exposes the three actions
through the existing authenticated `models.fleet` service. Apply recomputes
the plan from current truth and requires the caller's exact reviewed plan hash,
idempotency key, and explicit confirmation. Release also requires an exact
adoption ID, idempotency key, and explicit confirmation.

## Capacity truth

Configured harness routes now declare bounded integer capacities rather than
having the team planner infer concurrency:

- `AR_HARNESS_WORKER_DECLARED_CAPACITY`
- `AR_HARNESS_REVIEWER_DECLARED_CAPACITY`

Both default conservatively to `1` and reject values outside `1..64`. The
planner will not approve more seats than a route explicitly declares.

## Public contract

Added:

- `contracts/product/inference-team-adoption.schema.json`
- `inference-team-apply` API example
- `inference-team-status` API example
- `inference-team-release` API example

Regenerated package truth:

- application capabilities: 47
- OpenAPI paths: 47
- API examples: 47
- public schemas: 106
- OpenAPI SHA-256:
  `f020177ecc6e35e7fefd5754d92200bf97068bca81573f75c73a3e63facc522d`
- examples SHA-256:
  `04b34fe6b6113a38832d9fec643528af32384d39fdff132fcbac58a801a7a4aa`

The runtime adoption results are validated directly against the new public
schema in the focused lifecycle test.

## Semantic-ledger truth

The required TQ tool ledger now marks these semantics as conditionally
composed:

- `fleet_team_apply`
- `fleet_team_status`
- `fleet_team_release`

The condition is precise: the plan must adopt sufficient already configured
routes and all required AR capabilities must still accept requests. This moves
the 21-tool ledger to:

- composed: 8
- conditionally composed: 6
- partial: 3
- implementation only: 1
- missing: 1
- intentionally rejected: 1
- intentionally retired: 1
- production-composed equivalents: 14
- remaining production gaps: 7

## Verification

Focused verification completed without loading a model:

- API contract package: 8 passed
- adoption, component-service, and durable-agent-graph batch: 21 passed
- harness bootstrap plus focused graph/startup/fabric cases: 14 passed
- required-tool semantic ledger: 7 passed
- adoption runtime/public-schema batch: 4 passed
- Ruff over all changed Python and focused test files: passed

The tests cover successful apply/status/release, replay, route and capability
drift, refusal of unready capability evidence, rollback cleanup, logical-team
deletion, explicit route capacities, service-level dispatch, regenerated
contracts, and durable-store integrity.

## Honest remaining boundary

This lifecycle does not make configured routes actively healthy merely because
they exist. Status therefore reports request readiness as
`configured_unverified` until an owner supplies active health truth. Execution
itself now consumes the singular route owner's current health and capacity
truth and fails closed; it does not turn adoption status into a probe or invent
route, worker, or global queue pressure that no owner publishes.

The next bounded foundation work is the missing `fleet_load_preset` / new-local
model-worker transaction. It must extend the same ownership rules rather than
changing this existing-route adoption authority into a broad lifecycle owner.
