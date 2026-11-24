# Agent Rocko aggregate inference-fleet status report

Date: 2026-08-30

## Outcome

Agent Rocko now exposes one bounded, deterministic, read-only aggregate fleet
projection through the existing authenticated `models.fleet` capability:

- direct/application action: `models.fleet?action=status`
- remote route: `POST /api/v1/models/fleet`
- public port: `10190`

This is non-UI foundation work. It adds no listener, daemon, Python, venv,
model weight, install, model start, resource reservation, health probe, live
team, or process.

## Singular owners joined

`src/agent_rocko/inference_fleet_status.py` joins existing owner projections
without copying their lifecycle authority:

- the versioned inference-engine preset catalog;
- optional-component qualification and installed-state truth;
- the two sanitized configured harness routes plus endpoint-free live
  occupancy from the singular H1 runtime when a harness is configured;
- endpoint-free lifecycle, publication, and live occupancy truth for dynamic
  local routes from the singular inference-fleet manager;
- the first bounded private-worker inventory page and its durable collection
  revision;
- the H2 resource broker budget, revision, active leases, and counters; and
- exact resource lease identities whose `operation_id` matches a private
  worker generation.

An operation match is labeled as a match, not falsely promoted to exclusive
ownership. Dynamic route status is reduced to route identity, lifecycle,
publication, worker generation, and capacity counters. Private endpoints and
process identities are never returned.

## Boundedness and pressure accuracy

The public projection returns at most 100 dynamic route-status rows, 100
private workers, and 100 active resource leases. The production binding
requires the private-worker owner's existing keyset-paged `inventory_page`;
it does not fall back to an unbounded whole-table `list`.

Resource reservation pressure is calculated from every active lease already
present in the H2 broker's bounded snapshot, including leases after the first
100 returned to the caller. Worker-to-operation matching uses that same full
snapshot. Pagination therefore cannot understate reserved pressure or hide an
exact matching lease from a returned worker.

The projection rejects duplicate lease identities, an `active_count` that
does not match the broker's active lease set, malformed booleans, invalid
worker states, and malformed timestamps rather than coercing internal owner
truth.

The local model-route manager maintains an exact active-invocation counter
beside each bounded semaphore. It increments only after a nonblocking permit
is acquired and decrements before the permit is released. Aggregate reads use
that supported counter rather than private semaphore state. Since this route
owner never queues a saturated call, it reports `queued_invocation_count=0`
and `queueing_enabled=false` explicitly. Counts above capacity, contradictory
availability, or a queue claim on a non-queueing route fail closed.

The fixed H1 worker/reviewer routes now use the same direct-owner pattern.
`ModelHarnessRuntime` increments an exact route-identity counter around every
standard or mediated execution and decrements it in `finally`.
`HarnessBootstrap` joins those counts to the declared fixed capacities and
reports endpoint-free available capacity, explicit zero-queue truth, and
shutdown refusal. It does not inspect semaphores or infer calls from leases.

Execution binding records generation and configuration without issuing a
health request. The returned dynamic executor performs exactly one health
check outside the fleet-wide lifecycle lock, then rechecks generation,
configuration, publication, and nonblocking capacity under that lock before
taking a slot. A slow health transport therefore cannot serialize unrelated
route/lifecycle work, and a route change during the probe still fails closed.

## Readiness semantics

Readiness is deliberately conservative:

- a private worker in `loaded` is request-ready;
- a non-loadable worker in `ready` is request-ready;
- a loadable worker merely in `ready` is `model_not_loaded`;
- a `busy` worker is `busy_capacity_unknown`;
- transitional, unhealthy, and stopping states remain non-ready; and
- a fixed harness route with capacity but no aggregate health observation is
  `capacity_available_health_unobserved`;
- a published dynamic route with capacity but no aggregate health observation
  is `capacity_available_health_unobserved`; and
- a full dynamic route is `saturated` and rejects immediately instead of
  hiding work in an unowned queue.

Engine metadata, an installed component, or a configured route alone never
becomes false live readiness.

## Exact effect boundary

Every aggregate response reports:

- `active_health_probes_performed=false`
- `executes_commands=false`
- `mutates_state=false`
- `starts_models=false`
- `reserves_resources=false`
- `secrets_included=false`
- `private_endpoints_included=false`

The projection contains no clock read or random identity. Its source
fingerprints and projection hash are deterministic over exact joined truth.

## Honest remaining status gap

Fixed harness and dynamic local model routes now publish exact live occupancy
and explicit non-queueing truth from their singular execution owners.
Aggregate status deliberately does not issue health probes, and the generic
private-worker lifecycle has no common queue metric. These dimensions remain
explicit rather than guessed:

- configured-route active health;
- private-worker live queue pressure; and
- global-scheduler waiting-queue pressure.

`fleet_status` remains `partial` in the 21-tool semantic ledger for only those
facts. This checkpoint does not overclaim donor parity.

## Generated contract truth

The capability/path count is unchanged and the aggregate example is now in
the generated native API package:

- 47 application capabilities;
- 47 OpenAPI paths;
- 44 API examples; and
- 105 product schemas.

Generated identities:

- OpenAPI SHA-256:
  `8fa80d11601a9bc43eee4e178927bbea773c00e6e3d95e5b8463ae0cc4319e45`
- examples SHA-256:
  `f5edfd48ef132ddb765770153a003d389e48d3545c6d9f88236abf174235262d`

The status action uses the existing strict action request and response
envelope plus a native example. No redundant listener or capability was
introduced.

## Verification

Focused evidence passed:

- 5 aggregate-status unit tests, including no-effect behavior, deterministic
  owner joins, bounded worker rejection, strict type rejection, and pressure/
  matching correctness beyond the returned lease page;
- 10 aggregate-status and adjacent component-service tests;
- 8 generated API contract tests;
- 7 exact semantic-ledger tests;
- one bounded production-startup reconciliation test; and
- focused Ruff over the changed implementation and tests.

The later dynamic-route occupancy seam added 12 passing focused tests in 4.72
seconds. The concurrency test used a blocking fake adapter, exercised the live
counter while one invocation was active, and launched no child process,
listener, model, GPU work, WSL, or download. Ruff remained clean.

The fixed-route seam then passed 52 focused H1 runtime, bootstrap, aggregate
projection, and component-service tests. A blocking fake adapter proved that
an active call appears as one occupied slot, cancellation returns the slot to
zero, and shutdown marks the fixed route non-accepting. This seam also launched
no model, GPU work, listener, download, WSL session, donor daemon, or child
process.

A follow-up lock review deliberately paused the fake health method and proved
another thread could acquire the fleet lifecycle lock during that single
probe; the route was re-fenced before its fake provider call. The exact route
execution and resolver subset passed 14 focused tests in 4.31 seconds.

The previously passing remote HTTP and mediated-service coverage was not
repeated after changes confined to strict internal status-source validation.
No GPU/model execution was relevant.

An independent CPU/static follow-up found and closed two fixed-route accounting
hazards. Worker/reviewer routes may no longer collapse onto one
provider/origin/model activity identity through different endpoint paths, and
each invocation now pins the immutable route used by both its increment and
its `finally` decrement. This prevents cross-role double-counting, retained
occupancy, and cleanup masking of an original provider cancellation if an
executor replaces its public route attribute during a call. The exact four-file
runtime/bootstrap/projection/component-service subset now passes 54 tests;
Ruff lint and format checks are clean. No process, model, GPU, network, WSL, or
UI work was used.

## Next bounded foundation boundary

Inspect the existing scheduler and worker owners for a genuine bounded read
projection before changing either incomplete queue dimension. If no owner has
the fact, retain `unavailable`; do not create a second queue or infer live
health from configuration.

After read truth, the larger remaining inference lifecycle is one reviewed
adoption transaction for preset/model/team intent, exact worker generations,
H2 leases, component locks, rollback, and durable adoption receipt. It must
consume the reviewed plan hash and must not silently start expensive work.

No UI work begins without first telling the user. Never create a persistent
goal unless the user explicitly asks for one.
