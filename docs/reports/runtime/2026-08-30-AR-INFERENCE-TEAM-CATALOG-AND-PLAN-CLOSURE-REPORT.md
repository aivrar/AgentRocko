# AR inference-team catalog and no-effect plan closure

Date: 2026-08-30

## Outcome

Agent Rocko now has a strict reusable inference-team specification catalog and
a deterministic no-effect team planner on the existing unified
`models.fleet` application service. This is non-UI foundation work. It adds no
listener, daemon, Python, venv, model weight, component installation, resource
lease, live team, or process.

The implementation deliberately separates three different truths:

1. reusable team definitions;
2. live configured model routes; and
3. durable logical teams in the CEO capsule graph.

The catalog does not mislabel live teams as presets and never treats a model
route as capsule ownership.

## Files and contracts

The strict catalog is:

- `config/product/inference-team-specs.json`

Its schema is:

- `contracts/product/inference-team-spec-catalog.schema.json`

Its implementation is:

- `src/agent_rocko/inference_team_specs.py`

It composes the existing engine authority in:

- `src/agent_rocko/inference_fleet_presets.py`

The public/direct/mediated binding remains the single capability and route:

- `models.fleet`
- `POST /api/v1/models/fleet`
- public port `10190`

## Reusable specifications

Catalog version `1.0.0` currently contains four review-gated structures:

- general quality-gated work;
- parallel coding and independent review;
- parallel research with a browser specialist; and
- a unified creator team spanning Omni/Comfy, TTS, and VME capabilities.

Every specification declares:

- one completion-owning coordinator;
- bounded role-group and seat ranges;
- explicit delegation/evidence/review edges;
- independent-review policy;
- default parallelism;
- required engine capabilities;
- exact required AR product capability IDs;
- ordered compatible engine preset IDs; and
- caller-supplied model, route, and new-route resource binding policy.

Validation fails closed on unknown fields, identities, role kinds, product
capabilities, presets, engine capabilities, edges, unreachable roles,
duplicate identities, invalid count relationships, missing independent review,
or more than 64 possible seats.

The engine-preset metadata was corrected to recognize the donor's browser,
media, and verification role kinds. This changes metadata compatibility only;
it does not grant a tool or start an engine.

## Catalog projection

`models.fleet?action=team_catalog` joins reusable structures to current engine
qualification and installation truth plus the two configured harness routes
when the optional harness is enabled. Configured routes are a separate bounded
array. Live logical capsule teams are explicitly not included.

Each reusable role reports its compatible preset candidates and whether at
least one qualified engine candidate exists. Every reusable specification
still reports `request_ready=false`: topology metadata cannot bind a live
model, route, worker, or resource lease.

## Deterministic team plan

`models.fleet?action=team_plan` accepts an exact team-spec reference, bounded
name, optional role bindings, and one H2 admission class. Each role binding is
strict and may choose exactly one of:

- an existing configured route; or
- a new local route described by an exact engine-preset reference,
  caller-supplied model identity, and exact total resource vector.

The planner returns:

- a stable plan ID and SHA-256 over all semantic inputs;
- the exact topology and role counts;
- the sole completion authority and independent-review requirement;
- configured-route role and aggregate seat-capacity checks;
- model and engine bindings;
- one deduplicated optional-component plan;
- pure H2 vector-admission previews evaluated sequentially against a copy of
  the exact broker snapshot;
- named conflicts, missing facts, and approvals;
- explicit proposed actions;
- owned-only rollback scope; and
- the remaining transactional apply gap.

Repeated calls against identical catalog, component, route, and resource
truth return the identical result. The plan uses no UUID or wall clock.

H2 preview calls the pure reservation transition against an in-memory state
copy. It does not call the durable broker's `admit` operation. Provider quota
and exclusive-workspace locks are truthfully deferred to a later atomic apply
recheck rather than guessed.

## Effect boundary

Every response states the following exact negative effects:

- `plan_persisted=false`
- `executes_commands=false`
- `mutates_state=false`
- `installs_components=false`
- `starts_models=false`
- `reserves_resources=false`
- `creates_logical_team=false`
- `apply_available=false`

An existing-route plan can be `review_ready` only when every role has an exact
known route and aggregate requested seats fit its conservatively declared
capacity. A new-local-route plan remains an approval-bearing preview until the
separate fleet-team apply transaction owns exact component locks, model-worker
creation, H2 leases, agent-graph membership, rollback, and a durable adoption
receipt.

## Generated contract truth

The application-service count and route count remain unchanged:

- 47 application capabilities;
- 47 OpenAPI paths;
- 43 API examples; and
- 105 product schemas.

Generated identities at this checkpoint:

- OpenAPI SHA-256:
  `c5423e4e2bf2faa3ea7b8f6c20c795f8d88864addff6631b1b3dd2513722c22c`
- examples SHA-256:
  `5f3abb3620c709cd4f73fcbf011344bf9c16348896de0ec05de607e25c620d13`

## Semantic-ledger truth

The exact 21-tool ledger now reports:

- composed: 8;
- conditionally composed: 3;
- partial: 6;
- implementation only: 1;
- missing: 1;
- intentionally rejected: 1; and
- intentionally retired: 1.

Eleven semantic needs have a production-composed equivalent; ten retain an
intentional gap. `fleet_team_catalog` is composed.
`fleet_team_plan` is conditionally composed for exact configured-route plans;
new-route planning remains preparatory until apply owns the worker generation.

## Verification

Passing focused evidence:

- 15 inference-fleet, inference-team, and component-service tests;
- 8 generated API contract tests;
- 18 portable packaging tests;
- 7 exact semantic-ledger tests;
- 35 remote HTTP and mediated-service tests;
- 17 application-service registry tests;
- one bounded startup-reconciliation test; and
- focused Ruff over all edited Python and tests.

No GPU or model execution was relevant. The known multi-minute whole-source
reconciliation test was not redundantly replayed.

## Honest next boundary

The next bounded read-only foundation target is aggregate fleet status. It
must join configured routes, optional engines, private-worker generations,
exact H2 lease attribution, and truthful readiness without becoming another
lifecycle owner.

After that, the remaining inference lifecycle is one reviewed adoption
transaction and its exact status/release generation. That work must consume
the plan hash; it must not recompute missing choices during apply.

No UI work begins without first telling the user. Never create a persistent
goal unless the user explicitly asks for one.

## Superseding aggregate-status addendum

The next boundary named above is now implemented and verified. Continue from
`docs/reports/runtime/2026-08-30-AR-AGGREGATE-INFERENCE-FLEET-STATUS-REPORT.md` for current status
semantics and generated identities. Current generated truth is 47
capabilities/paths, 44 examples, and 105 schemas. `fleet_status` remains
partial only because active configured-route health and live route, worker,
and global waiting-queue pressure have no common bounded owner projection.
