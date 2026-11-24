# Agent Rocko self-awareness, self-building, and orchestrator audit

Date: 2026-08-29

Status: planning and code audit complete; no product or UI code changed

## Executive finding

Agent Rocko's intended self-awareness is operational self-knowledge, not a
claim of consciousness. The intended product can identify the exact build it
is running, understand how capabilities map to source and runtime resources,
recognize a genuinely missing capability, construct a bounded candidate,
qualify it independently, let an external guardian promote or reject it,
restart safely, roll back if necessary, and resume the user's original work.

The repository already contains substantial, qualified implementations of the
hard safety and durability mechanisms for that design:

- a bounded implementation and capability graph;
- a durable master/sub-orchestrator capsule graph;
- durable operation DAGs, global resource admission, recursive supervision,
  schedules, mailboxes, visibility grants, context checkpoints, and history;
- isolated immutable self-build candidates with explicit effect policy;
- independent qualification, evaluation, review, promotion, rollback, and
  operation resume;
- a small native Windows guardian outside the replaceable Linux runtime;
- controlled trajectory, held-out evaluation, canary, activation, and rollback
  mechanisms for future learned policies and skills.

However, the normal application composition does not yet join all of those
pieces into a live self-aware, self-building master Rocko. `agent-rocko serve`
currently composes the product services and, when explicitly enabled, the H1
model harness. It does not construct the H3 agent graph, implementation graph,
historical archive, headless harness API/MCP projection, recursive capsule
supervisor, or the H4 self-build authority chain. The current application
service catalog also has no agent-graph, implementation, history, or self-build
capability endpoint.

The concise truth is therefore:

> AR has a strong and tested self-aware/self-building platform underneath it,
> but the ordinary installed app is not yet the finished experience where the
> user can tell the persistent master Rocko to create sub-orchestrators or build
> any missing feature into itself end to end.

## What "self-aware" means in the plan

The controlling definition is in `docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md`, section 2,
and the expanded inventory is in
`docs/research/design/TQ-TO-AGENT-ROCKO-HARNESS-GRAND-DEEP-DIVE.md`.

Self-awareness means AR can answer, from current authoritative data:

1. Which build, source revision, schemas, component versions, and dependency
   locks are running.
2. Which capability satisfies a request and which ingress route, tool,
   adapter, files, dependencies, models, tests, permissions, and evidence
   implement it.
3. Which capabilities are installed, available, disabled, blocked, degraded,
   unqualified, obsolete, or due for update.
4. Which dependencies are shared, optional, or approved compatibility
   exceptions.
5. Which processes, internal listeners, GPUs, models, operations, agents,
   workspaces, artifacts, and leases AR owns right now.
6. Which tests and benchmarks qualify those capabilities and which exact hashes
   they verified.
7. Which plans, user decisions, failures, reviews, and previous repairs matter
   to a proposed change.
8. Which exact guardian-known release is the last healthy rollback target.

This is deliberately broader than repository search. It is meant to reconcile
source truth, package/build truth, configured capability truth, live runtime
truth, durable operation truth, evidence, and recovery state.

## The planned self-aware capability loop

The product loop is:

1. The user identifies a missing capability.
2. Rocko determines whether it is truly absent rather than disabled,
   uninstalled, unqualified, misconfigured, degraded, or permission denied.
3. Rocko maps the relevant implementation and dependencies.
4. Rocko drafts a bounded integration contract with acceptance criteria,
   non-goals, cost/effect disclosures, risk, restart scope, and rollback.
5. An authorized agent constructs an isolated candidate without changing the
   trusted running source.
6. All writes, commands, downloads, builds, tests, and artifacts pass through
   explicit policy and evidence boundaries.
7. Independent checks run; a separate reviewer assesses the exact candidate.
8. AR produces an immutable manifest, hashes, dependency evidence, SBOM,
   migrations, health checks, and rollback instructions.
9. The independent guardian promotes the exact approved build.
10. The new runtime proves identity, readiness, ownership, and requested
    behavior.
11. Failure automatically restores the prior healthy build and preserves the
    failed evidence.
12. Success resumes the original durable objective instead of ending at
    "restart completed."
13. Reusable lessons may become historical evidence, playbook candidates, or
    qualified skills through a separate promotion process.

Direct mutation of the active trusted build is explicitly not the normal
self-build path.

## Self-awareness that exists in code now

### 1. Structural implementation and capability graph

`src/agent_rocko/implementation_graph.py` implements
`ImplementationGraphIndex`, a bounded SQLite/FTS projection over an approved
workspace.

It currently provides:

- a source inventory with file roles, languages, hashes, Python symbols,
  imports, and calls;
- bounded `refresh`, `search`, `describe`, `verify`, `register_capability`, and
  `capability` operations;
- generation-bound cursors so a query cannot silently continue against a
  changed index;
- compare-and-swap capability registration and integrity verification;
- capability records binding status, owner capsule, build, ingress, tools,
  files, dependencies, models, tests, permissions, and evidence hashes;
- explicit capability states: implemented, partial, disabled, unqualified,
  blocked, and obsolete;
- fixed ceilings for file count, individual file size, total indexed bytes,
  and query results;
- default exclusion of `.git`, virtual environments, caches, build output,
  generated distributions, recovery data, symlinks, and likely secret files;
- standard-library AST parsing rather than runtime imports, reflection, or
  generated code.

`SelfBuildGapAssessment` and `assess_capability_gap` in
`src/agent_rocko/self_build_workspace.py` use those capability records to
classify a requested gap.

This is a real, tested implementation graph, but it is currently a manually
constructed/rebuildable projection. The normal `serve` bootstrap does not
instantiate or refresh it, and the current `state/` tree contains no installed
implementation-graph database.

### 2. Capability, component, runtime, resource, and artifact truth

Other current product authorities cover important parts of the intended
self-model:

- the frontend-neutral application-service catalog and dynamic availability;
- optional component catalog, installation, qualification, and lifecycle
  state;
- one H2 global resource broker and resource snapshots;
- exact process identity, containment, private-worker lifecycle, and complete
  shutdown receipts;
- model route and placement contracts;
- artifact manifests, hashes, lineage, operation/job documents, and build
  identity;
- content-free observability, correlated operation logs, and bounded debug
  evidence;
- native guardian state, last healthy release, rollback, handoff, and safe
  mode.

These authorities are more trustworthy than an LLM's memory. The unfinished
part is a single reconciled, always-current self-model connecting all of them.

### 3. Canonical history, context, and long-horizon recall

`src/agent_rocko/context_checkpoint.py` implements verified context
checkpoints, loss receipts, immutable checkpoint artifacts, permissioned fork
and handoff, exact source-event verification, and checkpoint-plus-tail restore.
Required middle constraints and tool-call/result groups cannot be silently
dropped.

`src/agent_rocko/historical_archive.py` implements a rebuildable exact/FTS
archive over declared canonical event payload paths. Reads are filtered by both
capsule and stream authority; exact recall rereads and verifies the canonical
event rather than trusting the index.

The concepts define five separate state owners per orchestrator capsule:

1. canonical append-only events;
2. workspace and durable operation state;
3. reviewed long-term memory;
4. the bounded model-facing working projection;
5. an optional provider-native Codex, Grok, or other session.

Compaction changes only the working projection. It does not erase canonical
evidence, working state, or reviewed memory. A native provider may own its
opaque internal session while Rocko retains the provider-neutral outer record.

The current archive is exact, structured, and lexical. Large-scale semantic
retrieval and multi-million-event evidence remain future qualification work.

### 4. Headless self-inspection surface

`src/agent_rocko/headless_harness_api.py` implements a bounded explicit JSON
dispatcher for:

- agent graph list/get;
- operation get, pause, resume, cancel, steer, attach, and detach;
- mediated tool catalog, pending work, status, and approval;
- implementation search, describe, capability, and status;
- history search, recall, and status;
- canonical event paging.

`src/agent_rocko/mcp_server.py` can project this authority as `ar.*` MCP tools.
The API is transport neutral and starts no listener by itself.

This code is tested, but current constructor searches show that the headless
API and MCP server are composed only in tests. They are not installed into the
normal unified ingress by `src/agent_rocko/cli.py`.

### 5. Current self-awareness drift found by this audit

`config/product/agent-rocko.json` still says:

- `packaging_status: preassembly`; and
- Python `qualification_status: dependency_qualification_required`.

That conflicts with the newest qualified portable artifact documented by ADR
0040: `AgentRocko-0.1.0-20260829-014249`, direct CPython 3.14.7, no venv, full
source/wheel/relocation/fresh-rootfs qualification.

The artifact manifest and qualification evidence retain the newer truth, but
the product metadata was not reconciled. This is concrete evidence that AR's
future self-awareness cannot merely read one configuration file; it must
compare declared product state with build manifests, installed identity,
qualification evidence, and live observation, then report disagreement.

There is also an important installed-versus-retained distinction. At audit
time, nothing was listening on the public AR port 10190. The visible root
envelope's `artifact-manifest.json` identified direct CPython 3.14.7 and rootfs
SHA-256 `47B4A4ECF86B26EE6304893AAF1729295B56C2EA1467E3B78E801226241E6CF4`.
The newer qualified `20260829-014249` artifact is retained under
`build/portable` with rootfs SHA-256
`4571CAFC3310A5343B8610F162CE019DD782DA757A070684C8C652D17584B90C`,
but it has not been promoted into the visible root envelope. A truthful
self-query must distinguish available, qualified, staged, active, and rollback
builds rather than calling the newest artifact "installed."

## Self-building that exists in code now

### Candidate and authority separation

`src/agent_rocko/candidate_qualification_authority.py` implements immutable,
revisioned candidate states and separates proposal, evaluation, review,
activation, disablement, supersession, and rollback. A proposer cannot evaluate
its own candidate; the reviewer is distinct from both proposer and evaluators.

Candidate kinds include memory policy, prompt supplement, routing policy,
skill, subagent specification, and code build. Qualification does not itself
deploy a candidate.

### Isolated candidate workspace

`src/agent_rocko/self_build_workspace.py` implements:

- an explicit effect policy for candidate reads, writes, processes, and
  artifact output;
- exact allowed source paths and executable identities;
- explicit network permission rather than ambient access;
- fixed file, byte, path, and change limits;
- rejection of traversal, symlinks, secret/runtime/build/distribution paths,
  base-tree drift, and undeclared scope;
- a trusted-source snapshot, exact before/after hashes, bounded file changes,
  content-addressed immutable candidate tree, manifest, provenance, and SBOM;
- durable candidate receipts and full re-verification on load/replay;
- preservation of the live source tree.

### Model-mediated candidate preparation

`src/agent_rocko/mediated_self_build.py` exposes only bounded candidate tools:

- `repository.self_build_status`;
- `repository.prepare_candidate_file`;
- `repository.prepare_candidate_plan`.

The current multi-file plan is limited to eight changes, 4,096 characters per
change, 32 KiB total new content, and sixteen selected qualification checks.
It requires the `repository.self-build` skill, exact write authority, and
durable approval. It creates and seals a candidate; it cannot qualify, review,
promote, or mutate the installed release.

`src/agent_rocko/mediated_candidate_commands.py` adds only a reviewed
candidate-check catalog and exact candidate-only execution. The provider cannot
choose shell text, executable, arguments, working directory, environment,
timeout, resources, evaluator, reviewer, guardian, or promotion behavior. The
candidate and source are rehashed after execution. There is intentionally no
generic shell.

### Qualification and review

`src/agent_rocko/mediated_self_build_qualification.py` independently recompiles
the provider-selected inert plan into host-owned exact qualification specs.

`src/agent_rocko/self_build_qualification.py` then:

- validates the exact candidate and qualification graph;
- admits only dependency-ready checks through H2;
- runs independent ready checks concurrently within fixed bounds;
- uses exact executable and argv, `shell=False`, sanitized environment,
  resource leases, process identity, bounded output, and timeout;
- records durable native evidence;
- rehashes the sealed candidate after every frontier;
- refuses ambiguous or mismatched replay.

Independent evaluation and review bind to the exact build and check outcomes.
The candidate author cannot waive required findings or promote itself.

### Guardian promotion, restart, rollback, and resume

`src/agent_rocko/self_build_guardian.py` implements the in-runtime promotion
transaction. It requires distinct proposer, evaluator, reviewer, and guardian
identities; exact build and evidence identity; reversible migrations; an
explicit runtime controller; health probes; a retained rollback tree; and a
checkpoint-bound original operation.

The transaction stops the prior runtime, activates the exact candidate, applies
idempotent migrations, starts and health-checks the candidate, resumes the
original operation, and retains durable phase records. If health fails, it
stops the candidate, reverses applied migrations, restores and restarts the
prior healthy build, and preserves the failure evidence.

`src/agent_rocko/installed_product_replacement.py` and the native Rust guardian
under `native/windows_guardian/` extend this to the installed portable product.
The native `AgentRocko.exe` is deliberately outside the replaceable six-file
runtime envelope. It owns exact manifest/hash checks, same-volume staged
switching, durable per-file journals, handoff acknowledgment, runtime build
identity, rollback/recovery, bounded restart retries, safe mode, and exact WSL
termination. It has no model, agent logic, scheduler, generic shell, or UI.

This realizes the design rule: Rocko must not depend on Rocko to recover Rocko.

The remaining H4 boundary recorded in ADR 0025 is a separately qualified
bootstrap mechanism for updating the stable guardian itself, plus broader
production-duration recovery evidence.

### What has actually been demonstrated

The repository retains more than unit-level intent:

- an integrated CPU-only journey diagnosed a deliberately absent feature,
  built a sealed candidate, ran two independent H2 checks, evaluated and
  reviewed it, promoted it while stopping/starting a real contained child,
  resumed the original operation, then proved automatic rollback with a bad
  candidate;
- a live Codex CLI 0.150.1 journey produced a bounded two-file candidate plan,
  selected two reviewed checks, passed independent compilation, qualification,
  evaluation, review, three guardian health checks, promotion, objective
  resume, and zero final resource/containment residue;
- native guardian fixtures proved replacement, rollback, tamper rejection,
  bounded retry, and safe mode;
- a real approximately 1.24 GB portable envelope was switched forward and
  rolled back;
- the latest complete headless portable generation was separately built,
  relocated, started twice, authenticated, exercised, shut down, and checked
  for process/port survivors.

The model never received guardian authority or a generic shell in those
journeys.

### What is not yet true in the ordinary app

The production `model_harness_from_environment` composition constructs one
worker/reviewer `ModelHarnessRuntime`. It does not supply a
`MediatedSelfBuildCandidatePreparer`, candidate-command runner,
implementation graph, qualification authority, or guardian transaction.

Consequently, even with `AR_ENABLE_MODEL_HARNESS` enabled, the current normal
chat is not yet the complete user-facing self-build loop. Today the safe chain
can be deliberately composed and has been qualified by tests and release
drivers, but the installed master Rocko does not automatically recognize a
missing feature in ordinary chat and drive the entire existing H3/H4 pipeline.

## Master Rocko and sub-orchestrators: the full concept

### Master Rocko

Master Rocko is intended to be the persistent primary relationship and the
CEO-like integration authority for objectives the user entrusts to it. It can
create, contract, monitor, redirect, and reconcile sub-orchestrators; protect
global budgets; combine shared artifacts and recommendations; and remain the
place where the user understands the permitted whole operation.

It is not omniscient and is not the root authority. The user remains root.
Rocko can discover, read, message, or control only the capsules and content the
user has granted it.

### A sub-orchestrator is not a worker

A worker receives one bounded assignment and returns a result. A
sub-orchestrator is a durable, directly addressable agent environment with its
own:

- identity, name, origin, parent relationship, and objective;
- chat and direct relationship with the user;
- system instructions, context construction, compaction, and provider-native
  session;
- private memory, workspace, temporary data, artifacts, and optionally mounted
  shared projects;
- durable operations, plans, inbox/outbox, event stream, schedules, workers,
  verifiers, reviewers, receipts, and recovery checkpoint;
- model/provider routing and endpoint affinity;
- CPU, RAM, GPU, storage, network, time, token, cost, and concurrency budgets;
- tool, connector, browser, filesystem, network, secret, and capability-pack
  grants;
- permission, visibility, lifecycle, and isolation policy;
- ability, when permitted, to launch bounded workers and further
  sub-orchestrators.

It can continue durable work while the user's master chat is idle or
disconnected. Idle capsules should become lightweight durable records rather
than keeping a model or process alive.

### Creation and ownership modes

The planned modes are:

1. Rocko-created delegated capsule, with a bounded contract and reporting
   relationship.
2. User-created shared capsule, later granted visibility/collaboration with
   Rocko.
3. User-created private capsule, invisible to Rocko's intelligence while the
   infrastructure still enforces global resource safety.
4. Promoted existing capsule, shared through a bounded provenance-preserving
   snapshot instead of silently merging all prior chat.

The user can chat directly with every visible sub-orchestrator, steer it,
inspect permitted evidence, pause/resume/stop it, and decide what it publishes
back to Rocko. A direct message enters the capsule's durable inbox and is
reconciled at a safe operation boundary rather than racing a leased transition.

### Visibility, communication, and control are independent

The concept specifies independent grants for:

- discovering that a capsule exists;
- seeing opaque health/resource metadata;
- receiving summaries;
- reading selected content;
- sending messages or publishing content;
- delegating objectives;
- adjusting budgets;
- controlling lifecycle;
- changing authority;
- archive/export.

Sharing one project, artifact, status summary, GPU, model endpoint, or provider
pool must not expose the capsule's entire history or private session.

Cross-orchestrator work uses typed messages, versioned shared artifacts,
claims, evidence, reviews, and project records. It does not merge unrestricted
conversation contexts. Every process, job, lease, artifact, log, provider
session, cache, browser profile, secret handle, and workspace needs exact
capsule ownership.

### Isolation and scale

Every capsule has mandatory logical isolation. Higher-risk work may use a
dedicated process, sandbox/container, or remote-node capsule. A child cannot
inherit authority broader than the delegating capsule owns. Filesystem and
network controls must be enforced at the execution boundary, not only in a
prompt.

The user may create many logical capsules; actual concurrent execution is
bounded by shared CPU/RAM/GPU, model slots, provider limits, storage, and
budgets. H2 is the single work-conserving broker. Master chat, cancellation,
shutdown, monitoring, and recovery keep protected capacity, and endpoint
affinity must not become permanent resource hoarding.

### Recovery model

The deterministic portable-distro fabric is intended to sit below all
intelligent capsules. It owns the registry, durable event access, global
resource/lease reconciliation, exact capsule process supervision, and recovery
inboxes. It applies authorized lifecycle commands but does not reason about
private work.

This permits the smallest correct restart:

- restart or quarantine one capsule without stopping Rocko or siblings;
- restart an optional service and only its dependents;
- restart master Rocko while the fabric and already-authorized children
  continue;
- perform coordinated fabric maintenance only for shared protocol/schema/core
  changes;
- use the native Windows guardian for full-distro corruption, runtime
  replacement, repeated failure, or safe mode.

When master Rocko returns, it should verify its build/self-model and recovery
envelope, load registry/grants, reconcile message watermarks, ask visible
children for bounded status packets in parallel, compare durable leases with
real processes, reconcile shared projects, inform the user of material change,
and resume its own objective. It does not reload every child transcript.

## Master/sub-orchestrator code that exists now

### Durable capsule contracts

`src/agent_rocko/agent_graph_contracts.py` defines:

- capsule kinds `master_orchestrator`, `sub_orchestrator`, `worker`, `verifier`,
  and `reviewer`;
- origins `system`, `user`, and `delegated`;
- active, waiting, paused, passivated, completed, failed, cancelled, and
  archived lifecycle states;
- logical, dedicated-process, sandbox, and remote-node isolation levels;
- eleven explicit visibility permissions;
- typed teams, goals, once/interval schedules, and complete graph snapshots;
- hard bounds of 2,048 capsules and depth 32.

`src/agent_rocko/durable_agent_graph.py` reconstructs and mutates that graph
through the canonical hash-linked event store. It supports capsule creation and
transition, grants and revocation, teams, goals, schedules, durable mailboxes,
and H2 preemption cancellation. Commands are idempotent and revision checked.
Passivation requires a checkpoint and proof from the resource broker that the
capsule owns no active lease.

### Durable work and supervision

`src/agent_rocko/durable_operation_graph.py` owns an immutable-artifact-backed
operation DAG with exact workload attempts, H2 leases/fencing, acceptance,
dependency failure, pause/resume/cancel, steering, checkpoint, detach, and
reattach.

`src/agent_rocko/recursive_operation_supervisor.py` runs the existing graph
with an exact executor mapping. It processes dependency-ready frontiers through
the one H2 broker, runs independent work concurrently up to a fixed ceiling,
then serializes verification, review, acceptance, terminal state, and release.
It never infers executors from task text. A reconstructed running/cancelled
effect or partial post-effect receipt is indeterminate and is not replayed.

`src/agent_rocko/durable_schedule_dispatcher.py` drives due schedules with a
bounded pass, exact handler IDs, atomic schedule-advance/prepared events, and a
per-occurrence OS lease. A crash after preparation but before terminal evidence
is marked indeterminate rather than rerun.

### Integrated proof

The H3 tests have exercised a master capsule and child through a two-stage
operation, H2 admission/release, adversarial middle-context retention,
permissioned handoff, passivation, fresh authority reconstruction, private
history isolation, wake, steering, reattachment, acceptance, and clean lease
closure. Later tests added concurrent dependency-ready frontiers, dependency
failure, crash ambiguity, exact scheduling, and no-replay behavior.

This audit reran the focused current code across agent graph, operation graph,
recursive supervisor, schedules, context, history, implementation graph,
headless API, candidate qualification, self-build, guardian, and learning:

`107 passed in 25.58s` on the local Python 3.13.11 development interpreter.

The newest portable artifact has separate recorded qualification on its direct
AR-owned CPython 3.14.7 runtime.

## What is still missing from the live master/sub product

The strongest misconception to avoid is equating "the classes exist and pass
integrated tests" with "the installed master Rocko is already running them."

Current normal composition lacks:

1. First-run creation and persistent boot of the master Rocko capsule.
2. An always-on in-distro capsule supervisor/fabric that reconstructs and
   activates the H3 graph.
3. Production bindings from capsule workloads to H1 role/skill/provider/tool
   execution through `RecursiveOperationSupervisor`.
4. Application-service routes to create, message, inspect, grant, steer,
   passivate, wake, archive, or directly chat with sub-orchestrators.
5. Direct child-chat surfaces and an Orchestrator Control Center. No visual UI
   work has begun, in accordance with the user's directive.
6. Automatic master reconciliation after restart across grants, messages,
   processes, leases, projects, and child status packets.
7. Normal production creation/refresh of the implementation graph and
   per-capsule historical archive.
8. The ordinary-chat bridge from "this capability is missing" through gap
   assessment, exact user approval, candidate creation, independent checks,
   review, guardian promotion, restart, and objective resume.
9. Representative live Codex/Grok/provider recursive repair/stagnation journeys
   using the general capsule supervisor rather than bounded qualification
   fixtures.
10. Physical dedicated-process/container capsule isolation beyond the existing
    contracts and general exact-process containment pieces.
11. Semantic/high-scale memory evidence and production consumption of learned
    skills/routing/context policies.
12. Neutral equivalent-task benchmarks against outside harnesses.

The current public catalog contains 32 capabilities for artifacts,
components, contracts, ComfyUI, harness chat/operations, logs, models,
observability, Omni, normalized operations, resources, settings, health,
shutdown, TTS, finished media, and VME. It contains no agent graph,
implementation/history, memory, skill-learning, or self-build service. The
H3 headless API also currently exposes graph list/get but not capsule creation
or durable messaging, so simply attaching it to HTTP would not finish the
product.

## Relationship to TQ and outside harness research

TQ supplied important donor behavior: ordinary versus durable work, worker /
verifier / reviewer separation, native Codex and Grok execution, evidence,
model routes, skills/tools, repository intelligence, history, concurrency,
experiments, trajectories, PRM/LoRA concepts, and one earlier self-development
success.

The audit correctly rejected TQ's two overlapping harness generations, local
resource pools, fragmented compaction rules, live runtime tool injection, and
untransactional self-development as the final AR architecture. AR is intended
to keep the proven behavior behind one event kernel, one operation/agent graph,
one context projection authority, one global scheduler/resource broker, one
evidence/review chain, and one guarded self-build path.

The principal researched harness donors were Hermes Agent, Pi, and Prime
Agent, with additional concepts from the broader watchlist and `rl-agents`.
The goal is not a feature-count claim. Features are assimilated only when they
improve AR's measured common workloads without weakening correctness,
authority, durability, recovery, privacy, or maintainability.

The latest documented planning estimates before the final pre-UI integration
were TQ transfer 97%, competitive behavior built 82%, complete planned harness
90%, H3 94%, H4 99%, H5 78%, and neutrally proven superiority 0%. Those are
scope estimates, not evidence that the installed app already offers the whole
self-aware/master-sub experience. In particular, H4's high score describes the
transactional safety mechanism, while product composition remains incomplete.

## Learning, experience replay, and future self-extension

The design carefully separates three products of experience:

1. A historical solution recalled as dated evidence.
2. A playbook candidate distilled from one or more episodes.
3. A qualified versioned skill with triggers, inputs, permissions,
   dependencies, resources, verification, failure handling, provenance,
   scope, update, disablement, and rollback.

`src/agent_rocko/learning_trajectory.py`,
`src/agent_rocko/learned_artifact_authority.py`, and the H5 evaluation modules
implement content-free immutable trajectories, frozen paired held-out tests,
quality-before-speed gates, an exact sign test, historical failure replay,
shadow candidates, explicitly named canaries, activation, and rollback.

The `rl-agents` influence is deliberately an offline deterministic DAG
simulator and budget/planning research input, not runtime reinforcement-learning
code with uncontrolled policy execution.

Only a controlled CPU fixture has qualified so far: 20 paired wins, three
historical failure replays, and three named canaries. No actual semantic skill,
routing policy, context policy, or model policy has yet been promoted into
ordinary live harness work. Production automatic rollback from live metrics,
real user-acceptance signals, and neutral benchmarks remain open. Automatic
skill promotion is intentionally deferred.

Most learned behavior should become optional modular skills that can be
installed, disabled, hot-reloaded, versioned, and rolled back without restarting
Rocko. Only genuinely new adapters, tools, protocols, or core behavior should
enter the stronger code self-build and guardian pipeline.

## No-voodoo and performance rules

The implementation consistently reflects the two standing rules:

- **No fancy precarious voodoo code.** Use explicit typed contracts, exact IDs
  and hashes, bounded loops/bytes/concurrency, compare-and-swap revisions,
  append-only evidence, declared dispatch tables, exact process incarnations,
  no task-text inference, no reflection-based route guessing, no arbitrary
  learned Python, no generic shell, and visible ambiguity/failure.
- **Speed is King; Quality is God.** Optimize verified accepted completion
  time. Run only dependency-ready independent work concurrently, use one global
  resource broker, protect interactive/recovery capacity, and never count
  contention, skipped review, or fast rejected work as speed.

These constraints are essential to self-building. Without them, a system that
can modify itself would be difficult to audit and dangerous to recover.

## Recommended assembly order before claiming the feature complete

This audit did not implement these items. The dependency-respecting next work
is:

1. Add one production orchestrator composition that creates/reconstructs the
   master capsule, canonical agent graph, history, implementation graph, and
   operation directory from the existing product state root.
2. Register frontend-neutral application services for agent graph discovery,
   capsule create/read/message/control/grants, implementation/history queries,
   and direct capsule chat under the existing authenticated single ingress.
3. Bind H3 capsule operations to the existing H1 role/skill/model/mediated-tool
   execution and H2 broker through `RecursiveOperationSupervisor`; do not add a
   second scheduler, queue, port, Python, or lifecycle authority.
4. Add an implementation-index lifecycle that refreshes incrementally and
   reconciles source, service catalog, optional components, build manifests,
   qualification evidence, guardian state, and live runtime observation.
   Surface contradictions such as the current stale `agent-rocko.json` rather
   than silently selecting one record.
5. Compose the existing H4 chain as a separately authorized self-build
   application service: gap assessment, bounded contract, user approval,
   isolated candidate, reviewed checks, independent evaluation/review,
   guardian request, restart verification, rollback, and original-objective
   resume.
6. Add restart reconciliation and per-capsule process supervision so master
   Rocko can restart while already-authorized children continue, within the
   exact scope rules.
7. Prove representative live model-backed journeys, cross-capsule privacy
   failures, repair/stagnation handling, and installed-product self-build from
   ordinary chat.
8. Add semantic/high-scale history and real learned artifacts only after the
   deterministic live product path is dependable.
9. Discuss UI options with the user before implementing the Orchestrator
   Control Center or any other visual surface.

## Authoritative source index

Primary planning and reconstruction:

- `docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md`, especially sections 2, 4-7, 14-18,
  20, 25, and 30-32;
- `docs/research/design/TQ-TO-AGENT-ROCKO-HARNESS-GRAND-DEEP-DIVE.md`, especially the TQ defects,
  self-awareness inventory, 14-stage self-build transaction, target
  architecture, and H0-H6 roadmap;
- `docs/research/design/AGENT-ROCKO-MENTOR-ASSESSMENT-AND-BUILD-PLAN.md`;
- `docs/reports/history/2026-08-16-SESSION-RECONSTRUCTION.md`;
- `docs/reports/history/2026-08-16-GROK-MENTOR-SESSION-REPORT.md`;
- `CURRENT-USER-DIRECTIVES.md`;
- `START-HERE-FULL-BUILD.md`;
- `docs/foundation/pre-ui-convergence-requirements.md`;
- `docs/foundation/pre-ui-headless-integration-and-qualification.md`.

Current decisions and reports:

- ADR 0019, durable recursive agents/context/knowledge/headless control;
- ADR 0020, transactional self-building and Linux containment;
- ADR 0021, benchmarked learning and policy promotion;
- ADR 0024, canonical mediated tools and durable provider turns;
- ADR 0025, native Windows guardian and installed replacement;
- ADR 0026, reviewed candidate command/test tools;
- ADR 0027, bounded recursive supervision and schedule dispatch;
- ADRs 0028-0040 for current headless product composition;
- `docs/reports/harness/2026-08-28-AR-H3-DURABLE-RECURSIVE-HARNESS-REPORT.md`;
- `docs/reports/harness/2026-08-28-AR-H3-RECURSIVE-SUPERVISOR-SCHEDULE-REPORT.md`;
- `docs/reports/harness/2026-08-28-AR-H4-TRANSACTIONAL-SELF-BUILD-REPORT.md`;
- `docs/reports/harness/2026-08-28-AR-H5-BENCHMARKED-LEARNING-REPORT.md`;
- `docs/reports/runtime/2026-08-28-AR-NATIVE-GUARDIAN-INSTALLED-REPLACEMENT-REPORT.md`;
- `docs/reports/ui/2026-08-29-AR-PRE-UI-INTEGRATION-QUALIFICATION-REPORT.md`.

Core implementation:

- `implementation_graph.py`, `self_build_workspace.py`,
  `mediated_self_build.py`, `mediated_self_build_qualification.py`,
  `self_build_qualification.py`, `candidate_qualification_authority.py`,
  `self_build_guardian.py`, `installed_product_replacement.py`, and the native
  Windows guardian;
- `agent_graph_contracts.py`, `durable_agent_graph.py`,
  `durable_operation_graph.py`, `recursive_operation_supervisor.py`,
  `durable_schedule_dispatcher.py`, `context_checkpoint.py`,
  `historical_archive.py`, `headless_harness_api.py`, and `mcp_server.py`;
- `learning_trajectory.py`, `policy_evaluation.py`,
  `historical_failure_curriculum.py`, `learned_artifact_authority.py`, and
  `benchmarked_learning.py`;
- `harness_bootstrap.py`, `model_harness_runtime.py`,
  `harness_application_services.py`, `cli.py`, and
  `config/product/application-services.json` for the actual current production
  wiring boundary.

## Final audit conclusion

The planning is coherent: self-awareness, master/sub-orchestrators,
self-building, learning, scoped restart, native recovery, global scheduling,
history, and privacy are one architecture, not unrelated features.

The code is also directionally aligned with that planning. The difficult
transactional and durable pieces are unusually far along and currently pass
their focused regression suite. The central unfinished work is convergence:
turning those qualified authorities into one always-running master Rocko and
capsule fabric behind the existing single ingress, then proving the ordinary
user journey without weakening any boundary.

Until that composition is done, the honest description is "qualified
self-aware/self-building and recursive-orchestrator foundation," not "finished
self-aware, self-building application."
