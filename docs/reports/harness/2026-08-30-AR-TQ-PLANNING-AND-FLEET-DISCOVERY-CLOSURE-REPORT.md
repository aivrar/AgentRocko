# AR TQ planning and fleet-discovery closure report

Date: 2026-08-30

## Outcome

Two retained TQ planning behaviors now have AR-owned production equivalents:

1. exact read-only operation allocation preview; and
2. versioned inference-fleet preset discovery plus deterministic recommendation.

This tranche did not add UI, load a model, use a GPU, install a dependency,
start a donor daemon, add a listener, create a second Python, or create a venv.
The only public ingress remains the authenticated Agent Rocko application
service on port 10190.

The machine-readable 21-tool semantic ledger now reports:

- composed: 7
- conditionally composed: 2
- implementation only: 1
- partial: 8
- missing: 1
- intentionally rejected: 1
- intentionally retired: 1
- production-composed equivalents: 9 of 21
- remaining production gaps: 12 of 21

## Exact allocation preview

The new `orchestrators.plan` capability exposes
`action=allocation_preview`. The implementation is in
`src/agent_rocko/orchestrator_fabric.py` and
`src/agent_rocko/orchestrator_application_services.py`.

The preview reuses the exact operation-creation projection instead of
reimplementing it. It therefore applies the same:

- capsule-subtree ownership and permission checks;
- workload, dependency, worker, reviewer, and review-coverage validation;
- recursive role/skill/tool visibility and routing policy;
- provider/model/privacy route selection;
- H2 resource-vector and parallel-width derivation; and
- bounded prompt construction.

It returns prompt byte counts and hashes, never prompt content. It also returns
dependency levels, critical-path count, maximum graph width, effective worker
limit, exact H2 requests, current broker revision/budgets/active counts, and a
decision hash. It creates no operation, lease, artifact, or model attempt.

## Versioned inference-fleet preset authority

The strict source catalog is:

- `config/product/inference-fleet-presets.json`

Its schema is:

- `contracts/product/inference-fleet-preset-catalog.schema.json`

Its implementation is:

- `src/agent_rocko/inference_fleet_presets.py`

The catalog currently describes five optional engine presets:

- local vLLM throughput;
- upstream llama.cpp;
- Buun llama.cpp for TurboQuant/TCQ;
- Rotor llama.cpp for RotorQuant; and
- Prism llama.cpp for Bonsai ternary models.

These are engine presets, not bundled model weights. Every record keeps
`model_binding=caller_supplied`. The lean product ships the small metadata
catalog only; all engines remain opt-in optional components.

Validation fails closed when a preset:

- references an unknown or non-inference component;
- omits one of that component's declared capabilities;
- duplicates identities;
- uses unknown fields or an invalid schema/version;
- exceeds bounds; or
- attempts to claim a prebound model.

The read projection joins each record to the singular existing optional-
component authority. It reports component and shared-group target identities,
qualification, installation state, catalog drift, and explicit request-
readiness truth. It does not create a second install or worker authority.

## Deterministic selector

`models.fleet?action=select` accepts only bounded typed arrays of required
capabilities and roles, a bounded task description, and a bounded candidate
limit. Selection algorithm version `1.0.0` uses explicit score terms for:

- exact required-capability matches;
- exact required-role matches;
- configured contiguous task-hint matches;
- qualification state;
- installed state; and
- stable catalog priority.

The final order has a deterministic preset-ID/version tie break. The response
contains each score term, missing requirement, matched public hint, a SHA-256
of the task text rather than the text in its decision receipt, the exact
component plan, and a decision SHA-256. Repeated calls against the same catalog
and component change token return the same decision.

The selector does not persist a selected preset. It does not confirm expensive
work. It does not install an engine, download a model, bind a route, reserve H2
resources, start a process, or open a port.

## Unified application and tool boundary

The production component service now also binds `models.fleet` at:

- `POST /api/v1/models/fleet`

It uses the existing authenticated `models:manage` scope and the existing
single application-service registry. The mediated application-service catalog
classifies it explicitly as read-only, so a qualified master/application-
service agent can call the same in-process capability without a duplicate API
client or approval for a no-effect read.

The public catalog now has 47 capabilities and 47 paths. The example package
has 42 examples. The regenerated manifest contains 104 schemas, including the
new fleet-preset schema.

Generated identities at this checkpoint:

- OpenAPI SHA-256:
  `dafe7b9a12c49d4fb45b7ecd6af4bc75ea3d165d659eb2915580ab88d3de792d`
- examples SHA-256:
  `4632aa9326a582798e2783dbb0ebb3922997078447672914b0832f9999915c28`

## Adjacent remote-contract repair

The audit found that `orchestrators.read?action=overview` existed in production
but was missing from the generated OpenAPI action enum. Its repeated
`operation_ids` field was also not declared as a string-array query type, so a
remote GET with explicit operation IDs could arrive in the wrong scalar shape.

The HTTP projection and OpenAPI schema now declare repeated `operation_ids`
with a 64-item bound, and the action enum includes `overview`. This changes no
authorization: the service still requires the exact capsule permission and
rejects any operation not owned by that capsule.

## Verification

Passing focused evidence:

- 19 fleet, component-application, mediated-tool, and semantic-ledger tests;
- 74 application HTTP, generated API, application-service, and portable-
  packaging tests;
- exact allocation-preview state-neutrality test; and
- focused Ruff over every edited Python and test file.

The slow full source-reconciliation fabric test was not repeatedly replayed.
Its newly affected static capability total passed in the bounded startup test;
the remaining expected domain tuple was corrected to include `models.fleet`.
No GPU or model test was relevant to this no-effect tranche.

## Honest remaining boundary

`fleet_load_preset` remains the single missing preset behavior. It must not be
implemented as an action string that starts arbitrary donor processes. A real
AR implementation must consume:

- an exact preset reference and catalog fingerprint;
- a caller-selected immutable model identity;
- an exact optional-component plan and confirmed qualified transaction;
- private-worker generations and private routes;
- H2 admission, leases, and fencing;
- rollback for every newly adopted owner; and
- one durable adoption receipt.

Fleet aggregate status and multi-role team catalog/plan/apply/status/release
also remain partial. The new engine catalog is a correct building block, not a
claim that live model fleets or inference teams are already adopted.

## Continuation rule

Continue non-UI foundation work from this report, the semantic ledger, and the
current directives. Do not begin UI work without first telling the user. Do
not create a persistent goal unless the user explicitly asks for one.
