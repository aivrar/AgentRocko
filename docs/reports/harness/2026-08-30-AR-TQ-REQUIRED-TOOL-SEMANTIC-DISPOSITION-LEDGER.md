# AR required TQ tool semantic disposition ledger

Date: 2026-08-30

## Outcome

The 21 TQ tool IDs required by retained profiles and skills now have one exact,
machine-readable semantic disposition at:

- `config/product/harness-library/required-tool-semantic-dispositions.json`

This is a truth and planning artifact, not a tool registry or alias map.
Reading it never imports or executes the preserved TQ payload. A later AR-owned
composition tranches implemented several recorded gaps through existing AR
application-service and lifecycle boundaries; the ledger itself still changes
no runtime composition.

The verifier and bounded read projection are implemented in:

- `src/agent_rocko/harness_required_tool_dispositions.py`

The verifier ties the ledger to the exact 21-ID source inventory in
`required-tool-source-manifest.json`, validates every named AR capability
against the static application-service catalog, requires every named authority
file to exist inside the repository, and fails closed if a non-composed item
lacks an exact gap.

## Production truth

Disposition counts:

- `adapt`: 10
- `unify`: 6
- `optional`: 3
- `reject`: 1
- `retire`: 1

Production-equivalence state counts:

- composed: 8
- conditionally composed: 7
- partial: 3
- implementation only: 1
- missing: 0
- intentionally rejected: 1
- intentionally retired: 1

Therefore 15 of the 21 semantic needs presently have a
production-composed equivalent:

- `check_task_status` -> `orchestrators.read?action=operation`
- `conversation_control_overview` -> bounded content-free
  `orchestrators.read?action=overview` over an explicit capsule ID and explicit
  operation IDs
- `create_task_plan` -> durable `create_operation` plus exact operation read
- `delegate_tasks` -> durable `create_operation` / `run_operation`, conditional
  on an installed request-ready harness inference route
- `fleet_list_presets` -> versioned `models.fleet?action=presets` joined to
  exact optional-component qualification and installed-state truth
- `fleet_load_preset` -> typed hash-bound `models.fleet?action=load_plan` then
  idempotent `load`, conditional on an already installed qualified engine, an
  already local verified model, Linux private-worker availability, a free
  private port, and current H2 admission
- `fleet_select_preset` -> deterministic read-only
  `models.fleet?action=select` with explicit score terms and no persisted
  selection or implicit load
- `fleet_team_catalog` -> strict reusable general, coding, research/browser,
  and creator structures through `models.fleet?action=team_catalog`, kept
  separate from live logical teams
- `fleet_team_plan` -> deterministic hash-bound
  `models.fleet?action=team_plan`, conditionally complete when every role binds
  an exact configured route with sufficient declared capacity
- `fleet_team_apply` -> durable idempotent existing-route adoption through
  `models.fleet?action=team_apply`, with current-plan/hash/readiness rechecks
  and exact `model_route_ref` persisted on every adopted role capsule
- `fleet_team_status` -> one durable adoption generation joined to current
  graph, capsule route references, sanitized configured-route, and
  capability-readiness drift
- `fleet_team_release` -> owned-only capsule cancellation and logical-team
  removal while configured routes remain externally owned
- `reasoning_allocation_preview` -> exact
  `orchestrators.plan?action=allocation_preview` projection with no operation,
  lease, or model execution
- `spawn_subtask` -> explicit child capsule plus supervised orchestrator chat,
  conditional on an inference route for model-backed execution
- `search_skills` -> bounded role/authority-filtered
  `implementation.read?action=qualified_skills` over active H5-qualified
  immutable publications only

No donor-name alias was added for any of these. AR's explicit durable operation
and capsule contracts are the equivalent workflows.

## Itemized disposition

| TQ tool ID | Disposition | Current production-equivalence truth | Main result or exact gap |
|---|---|---|---|
| `check_task_status` | unify | composed | Exact durable operation read is production-composed; ambient current-task guessing is retired. |
| `conversation_control_overview` | adapt | composed | One owner-authorized, bounded, content-free overview joins an explicit capsule with an explicit operation-ID set and reports allowed controls without ambient context guessing. |
| `create_task_plan` | unify | composed | A bounded reviewed durable operation DAG can be created without starting it. |
| `delegate_tasks` | unify | conditionally composed | H2-governed durable DAG execution exists; actual model execution requires an optional request-ready inference route. |
| `fleet_list_presets` | optional | composed | Five versioned optional-engine presets are strict-schema validated and joined to exact component, dependency-group, qualification, installation, and request-readiness truth. |
| `fleet_load_preset` | optional | conditionally composed | Exact `load_plan`/`load` realizes a caller-selected local verified model on an already installed qualified engine as one H2-owned private-worker generation and published route with rollback, replay, recovery, and exact release. It never installs or downloads implicitly; unqualified runtime variants remain unavailable. |
| `fleet_select_preset` | optional | composed | Typed roles/capabilities and bounded task hints produce a deterministic scored recommendation without persisting a choice, installing, binding a model, reserving resources, or starting work. |
| `fleet_status` | unify | partial | `models.fleet?action=status` joins engine state, sanitized configured routes, exact fixed- and dynamic-route active/available capacity with explicit zero queued requests, bounded worker generations, operation-matched H2 leases, reservation pressure, and a pageable content-free durable-frontier waiting projection. It does not probe health or admit work. Private-worker and global resource-broker live queue pressure remain explicit gaps; broker queue/history availability is false. |
| `fleet_team_apply` | adapt | conditionally composed | A review-ready existing-route plan is recomputed, hash/readiness checked, and durably adopted as deterministic role capsules carrying exact `model_route_ref` values plus one logical team. Dispatch resolves the reference with no provider fallback. New local routes still require the separate model-worker transaction and remain externally owned. |
| `fleet_team_catalog` | adapt | composed | Four strict reusable team structures declare topology, role/count bounds, completion authority, independent review, engine requirements, and exact AR capability references separately from configured routes and live teams. |
| `fleet_team_plan` | adapt | conditionally composed | A deterministic no-effect plan checks existing-route capacity, optional engine/component work, pure H2 vector admission, blockers, approvals, and owned rollback. Review-ready parity requires exact configured-route bindings; new-route apply remains separate. |
| `fleet_team_release` | adapt | conditionally composed | An existing-route adoption generation idempotently releases every effect it owns—capsules and logical team—while retaining graph history and never stopping externally owned routes. |
| `fleet_team_status` | adapt | conditionally composed | An exact existing-route adoption generation joins expected and current graph, capsule route references, configured-route, and capability evidence. Those references are the same no-fallback execution bindings; status reports drift without taking route ownership, exposing endpoints, or probing health. |
| `managed_operation_git_publish` | unify | implementation only | Three reviewed publication bindings exist, but no production publication catalog/backend is injected and no managed-operation publication capability is composed. |
| `reasoning_allocation_preview` | adapt | composed | The exact create-operation projection now returns route/skill/provider/prompt-hash, DAG levels, concurrency, H2 requests, and live broker revision without changing operation or lease state. |
| `run_skill` | reject | intentionally rejected | A mutable saved multi-tool recipe executor would bypass AR mediation boundaries; any successor must use immutable independently qualified skills and normal per-tool policy. |
| `search_skills` | adapt | composed | Production constructs the immutable skill-package authority and exposes bounded role/authority-filtered search over active H5-qualified publications without instructions or execution. |
| `spawn_subtask` | unify | conditionally composed | Explicit child capsules and supervised orchestrator chat replace detached helper spawning; multi-workload work remains a durable operation DAG and inference remains optional. |
| `workspace_branch` | retire | intentionally retired | The action-multiplexer alias is deliberately absent; useful atomic workspace semantics must remain separately authorized. |
| `workspace_checkpoint_compare` | adapt | partial | Sealed product candidates and implementation verification exist; general immutable checkpoint/materialized-experiment comparison does not. |
| `workspace_promotion_review` | adapt | partial | Product self-build has independent candidate review and native-guardian handoff, but not TQ's general workspace plan and selected-path review scope. |

## Important implementation-only distinctions

`managed_operation_git_publish` does not receive production parity merely
because these concrete AR bindings exist:

- `publication.commit_reviewed`
- `publication.push_reviewed`
- `publication.verify_reviewed`

They remain uncomposed implementation code until a reviewed catalog/backend is
deliberately injected through the production mediated boundary.

`AgentSkillPackageAuthority` is now constructed by normal orchestrator
production assembly and exposes a read-only qualified search through the
existing authenticated implementation service. It still does not make the 51
retained donor skills executable or add `run_skill`: only independently
published, active H5-qualified immutable AR packages can appear, filtered by
the requested role and required-authority set. Instructions and package paths
are omitted.

The donor `run_skill` behavior is rejected as a production shape because it
executes mutable persisted tool sequences. Preserving its source for review
does not grant it authority. A future workflow executor, if desired, must keep
immutable qualification, role/skill visibility, exact tool policy, approval,
cancellation, H2 resources, receipts, and replay boundaries intact.

## Verification

Focused verification completed through the latest closure:

- Ruff: clean for the ledger, allocation, fleet, HTTP/OpenAPI, and adjacent tests
- Pytest: 19 ledger/fleet/application-tool tests, 74 API/HTTP/packaging tests,
  and the exact allocation-preview test passed
- Latest dynamic-route occupancy seam: 12 focused process-free tests passed;
  Ruff was clean for the manager, projection, application service, and tests
- Fixed harness-route occupancy seam: 54 focused bootstrap, H1 runtime, fleet
  projection, and component-service tests passed after an independent
  cross-role identity and pinned-cleanup review; Ruff was clean for every
  edited runtime, projection, service, and test file

The tests prove exact 21-ID inventory equality, all disposition counts, exact
composed-equivalent IDs, concrete AR path validation, implementation-only
truth, exact-gap enforcement, drift rejection, and absence of donor imports or
execution.

## Production self-awareness integration

The verified ledger is lazily constructed with the other retained donor
libraries only when self-awareness or a donor-evidence page is read. Its
summary is reported under
`durable_state.donor_harness_preservation.required_tool_semantic_dispositions`.
Authenticated callers can inspect bounded filtered pages through
`implementation.read` action `donor_required_tool_dispositions` using the
`disposition` and `production_equivalent_state` filters. Failure records only
the local exception type and fails the page read closed; the ledger never
enables a donor registration or alias.

Focused production-integration evidence: the semantic-ledger and donor
self-awareness selection passed 4 tests (32 unrelated tests deselected), and
Ruff passed for both authorities, the application service, and their tests.

## Conversation overview closure

`orchestrators.read?action=overview` now composes the retained semantic need
without copying its donor execution shape. Callers must name one capsule and up
to 64 exact operation IDs. Every operation must be owned by that capsule. The
response contains identities, revisions, timestamps, state counts, and allowed
controls, but no objectives, prompts, transcript text, model output, mailbox
payloads, or inferred ambient work. The focused service test passes and proves
that private worker/reviewer prompts are absent from the returned projection.

The TTS preservation tranche also exposed a legal-Python indexing edge case:
two definitions in one file can share the same qualified name and kind. The
implementation graph now gives later redefinitions a deterministic occurrence
identity while preserving the original identity of the first definition. Its
focused index suite passes 7 tests.

## Allocation-preview and inference-preset closure

`orchestrators.plan?action=allocation_preview` reuses the same capsule,
review-coverage, tool-visibility, routing, prompt construction, DAG, and H2
projection used by durable operation creation. It returns prompt byte counts
and SHA-256 identities rather than prompt content and proves no operation,
lease, model request, or artifact was created.

`models.fleet` is one authenticated mixed-action capability on the existing
port 10190. Direct callers use that singular service. Model-mediated callers
receive an exact read projection and a separate approval-bearing effect
projection; load/release/team mutations can never enter through the read tool.
Its catalog contains only metadata for the optional vLLM, upstream llama.cpp,
Buun, Rotor, and Prism engine components. Every reference is checked against
`optional-components.json`; component capability omissions and catalog drift
fail closed. The selector is algorithm-versioned, stable-tie-broken, and
reports every score term and qualification blocker. Actual models remain
caller-selected, and the response explicitly reports `request_ready: false`
until another owner binds a model and private-worker route.

No donor-name `fleet_load_preset` alias was added. AR instead composes the
semantic need through the singular `models.fleet` lifecycle: a strict
`load_plan` binds the exact preset, installed runtime, caller-selected local
model identity, resources, private worker, and route; `load` consumes that
reviewed hash through an idempotent compensating transaction. It publishes
only after exact readiness and owns recovery, rollback, artifact reference,
worker generation, H2 lease, and release. Installation and model acquisition
remain separate explicit operations, and unqualified runtime variants remain
unavailable rather than silently substituted.

## Inference-team catalog and plan closure

Read
`docs/reports/runtime/2026-08-30-AR-INFERENCE-TEAM-CATALOG-AND-PLAN-CLOSURE-REPORT.md` for the exact
catalog, planner, generated-contract identities, and verification evidence.
The reusable catalog now contains general, coding, research/browser, and
unified creator structures. The planner is state-neutral and hash-bound; it
never installs, loads, leases, creates a live team, or persists a selection.
It can return `review_ready` only for exact configured-route bindings with
sufficient declared capacity. New local routes remain an approval-bearing
preview until the separate apply transaction owns exact worker generations.

## Operational inference-team route binding

The conditionally composed team lifecycle now includes actual capsule-bound
execution. Apply persists the reviewed `model_route_ref` on each deterministic
role capsule. Ordinary chat and recursive worker/reviewer dispatch resolve the
exact reference at execution: fixed worker/reviewer references select their
canonical harness executors, while dynamic routes use the singular local fleet
owner with exact generation/configuration, active-health, and nonblocking
capacity fencing. Missing, changed, unhealthy, or full routes fail closed with
no bootstrap-provider fallback. Unbound and legacy schema-v1 capsules retain
the prior explicit bootstrap behavior. Focused production composition is 25
passing tests with no model/GPU work.

Dynamic resolution itself performs no health I/O. The returned executor makes
exactly one execution-time health check outside the fleet-wide lifecycle lock,
then reacquires that lock to recheck generation, configuration, publication,
and nonblocking capacity before taking a slot. This prevents a slow private
health transport from serializing unrelated routes or lifecycle work while
preserving fail-closed dispatch truth.

## Dynamic local-route occupancy closure

`models.fleet?action=status` now receives an endpoint-free, no-health-probe
capacity snapshot from the singular `InferenceModelFleetManager`. Each dynamic
route reports its exact active invocation count, immediately available
capacity, zero queued invocations, and `queueing_enabled: false`. Saturated
calls still fail immediately at the existing nonblocking capacity gate.

The counter is maintained beside the bounded semaphore for the exact duration
of manager-owned inference and is removed after the final invocation exits.
Status never reads private semaphore attributes, infers occupancy from process
state, exposes the private listener, starts a probe, or becomes a second
lifecycle owner. Contradictory counts, capacity, publication state, or queue
claims fail the aggregate projection closed.

The same process-free concurrency seam proves that the one execution-time
health check does not hold the fleet-wide lifecycle lock. A second thread
acquired that lock while the fake health transport was deliberately paused,
after which generation/publication/capacity were re-fenced before the fake
provider ran.

This improved the partial `fleet_status` equivalent without overstating full
parity. At that checkpoint, fixed bootstrap-harness route occupancy,
private-worker internal queue pressure, and a whole-product global scheduler
waiting-queue projection remained outside the tranche. The focused seam used a
blocking fake adapter and no model, GPU, WSL, download, listener, or child
process; 12 tests passed in 4.72 seconds. The next closure removes the fixed
route gap.

## Fixed harness-route occupancy closure

The fixed worker and independent-reviewer routes now expose the same bounded,
endpoint-free occupancy truth as dynamic routes. `ModelHarnessRuntime` owns an
exception-safe counter keyed by exact provider/origin/model identity around
every standard execution and every mediated multi-turn execution. The public
projection reads only the count for each configured fixed route; it never
reads a semaphore, endpoint, prompt, response, or process identity.

`HarnessBootstrap.fixed_route_statuses()` joins those live counts to the exact
declared worker/reviewer capacities and reports immediate available capacity,
zero queued invocations, non-queueing truth, and shutdown refusal. A count
above declared capacity fails closed. The component service merges these rows
with manager-owned dynamic route rows and rejects duplicate route identities.

Cancellation and provider failure cannot retain occupancy because decrement
is in the execution owner's `finally` path. The focused blocking-adapter seam
observed one active call, cancelled it, observed zero, and then verified that
shutdown changes the route to non-accepting. This left private-worker internal
queue pressure and a whole-product global scheduler waiting-queue projection
as the honest `fleet_status` gaps at that checkpoint. No model, GPU, network
listener, download, WSL session, donor daemon, or child process was used. A follow-up
review also rejects worker/reviewer routes that share one activity identity and
pins each invocation's route across its increment/decrement pair, so a mutable
executor cannot double-count, retain occupancy, or mask its original
cancellation during cleanup; 54 focused tests passed.

## Global scheduler waiting projection closure

`models.fleet?action=status` now reads one bounded page from the existing
`ProductOperationProjectionDirectory`. Each durable graph source derives one
content-free `GlobalReadyFrontier` from one exact graph/source revision and
reports separate counts for ready-but-unadmitted, dependency-waiting,
future-not-yet-eligible, and failed-dependency work. The aggregate retains the
directory generation/revision, exact source coordinates, observation time,
cursor, coverage, and `has_more` truth. Global coverage is true only for an
uncursored first page with no tail; a later cursored page remains an explicitly
incomplete slice even when it is the final page.

The projection rereads the same directory page as a revision fence and fails
closed if its generation, revision, or operation identities change. Source
identity, graph revision, frontier revision, and observation-time mismatches
also fail closed. It never calls scheduler or broker admission, never exposes
work objectives, prompts, paths, or endpoints, and never invents a broker
queue or admission history. Those broker fields are explicitly unavailable.

This closes the global durable-frontier waiting-read gap without claiming a
request queue that no authority owns. `fleet_status` remains partial because
neither the global resource broker nor the private-worker request owners expose
shared bounded live queue-pressure snapshots. The durable frontier is not
conflated with broker backpressure. The tranche used only pure/static CPU tests;
it did not start a model, GPU workload, network listener, donor process, WSL
session, or UI. Fifty-nine focused scheduler, directory, fleet, component,
ledger, and CLI-composition tests passed, and focused Ruff was clean.

Root independently reran the completed seam together with the existing global
work scheduler and durable-operation graph contracts: 76 tests passed in
13.57 seconds. Ruff was clean across all nine changed Python/test files, and
the exact post-run survivor check found no Python, FFmpeg, or FFprobe process.
