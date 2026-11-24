# TQ to Agent Rocko harness grand deep dive

Date: 2026-08-27  
Status: architecture and implementation audit; no UI or runtime code changed  
Scope: TQ Server donor harness, current Agent Rocko harness foundation, current
AR planning, and the current official feature surfaces of the principal and
secondary outside harness references.

## Executive conclusion

TQ is a serious and unusually broad harness donor. It already contains durable
managed operations, explicit user control, model and route qualification,
parallel workers, reviewers, evidence receipts, recovery, memory and workspace
indexing, tools and skills, browser and artifact support, evaluation, telemetry,
and several reasoning and learning experiments. It is not a toy and it should
not be discarded.

TQ is also not the final Agent Rocko harness. Its strongest behavior is divided
between two overlapping generations:

1. A very large live legacy product centered in `agent/`, `remote_api/`, and
   `tools/`.
2. A newer, stricter event-sourced execution candidate centered in
   `tq_kernel/`, `tq_runtime/`, and `tq_coding/`.

The strict candidate has much better authority, idempotency, lease, approval,
artifact, write-gateway, and restart semantics, but it is not yet the single
runtime underneath ordinary TQ chat and managed operations. It is primarily
exercised through its own tests, evaluator adapters, CLI paths, and scripts.
The live product still owns most real behavior. That split is the largest
architectural issue to solve during the TQ-to-AR transfer.

The second major issue is fragmentation. TQ has useful resource controls,
concurrency controls, context handling, compaction, recovery, and learning
components, but several independent implementations make local decisions.
There is no one global scheduler and resource broker governing every model,
worker, verifier, browser, build, media job, tool process, GPU, provider rate
limit, and foreground interaction. There is also no one context projection and
compaction authority across live turns, manual compaction, restore, and durable
operations.

The third major issue is the meaning of “self-improving.” TQ can develop itself
through a disciplined documented workflow and one real multi-file repair was
proved. It also has a gated runtime toolmaker, learned-skill admission, PRM
training, trajectory capture, LoRA preparation and comparison, and a disabled-
by-default improvement scheduler. These are valuable parts. They do not yet
form the product-level, transactional, guardian-protected feature-building loop
required for Agent Rocko.

Agent Rocko should therefore preserve TQ's proven behaviors, consolidate its
authorities, and replace its accumulated topology. AR must not copy the giant
legacy loop and then place a second strict loop beside it. The goal is one
event-sourced harness kernel, one durable agent/operation graph, one context
projection engine, one dependency-aware scheduler, one global resource broker,
one evidence/verification/review system, and one guarded self-build pipeline.

The competitive objective is also precise: AR is not complete merely when it
has a longer feature list than Hermes Agent, pi, Prime Agent, or the secondary
idea donors. “Beat” means passing common reproducible workloads with better
usefulness, completion correctness, latency, throughput, operator control,
restart recovery, resource efficiency, extensibility, and safe self-building.
No unmeasured “best harness” claim is acceptable.

## Governing AR intent

This audit interprets the harness as one subsystem of the final Agent Rocko
product already defined by the current directives:

- AR is one fresh, lean, portable Linux distro assembled from TQ, TTS, Omni,
  and VME Linux capabilities. It is not four donor distros stacked together.
- The separate VME Windows build is ignored.
- AR owns one directly installed CPython 3.14.7 baseline with no default venv.
- AR exposes one public ingress, currently assigned `127.0.0.1:10190`.
- Internal listeners are private, supervised implementation details.
- Heavy inference engines, llama.cpp variants, ComfyUI/Omni packs, TTS engines,
  Codex CLI, and Grok CLI are optional, dormant components.
- AR owns every process it starts and shutdown must terminate the complete AR
  process tree and, if necessary, its own WSL distro containment boundary.
- Every operation must produce comprehensive, correlated, bounded, redacted,
  durable debug evidence.
- UI work still requires advance notice to the user. This audit started none.

The harness must serve the whole distro. It is not only a coding agent. It must
coordinate coding, research, browsing, speech, media creation, ComfyUI graphs,
rendering, model management, installation, updates, diagnostics, recovery, and
its own safely governed development.

## Audit method and evidence rules

The local TQ donor was inspected read-only at:

`E:\linux\template\app\apps\TQ_Server`

The review covered its maintained documentation, ADRs, source topology,
registries, runtime and coding kernel, managed-operation implementation,
context and session implementations, tool/skill/profile surfaces, evaluator,
tests, isolated side work, and the current dirty-tree state. Current AR plans,
directives, audits, transfer ledgers, and source status were reconciled at
`E:\AgentRocko`.

Evidence is classified as follows:

| Label | Meaning |
|---|---|
| **Proven live** | Current product path plus meaningful live or end-to-end evidence exists. |
| **Implemented** | Real source and deterministic tests exist, but live product integration or neutral production proof is incomplete. |
| **Partial / experimental** | A bounded subset or opt-in experiment exists; its name must not imply the complete target behavior. |
| **Prototype only** | Fixture-backed, shadow, design, or UI prototype; not a runtime capability. |
| **Absent as one authority** | Related pieces exist, but the required unified product authority does not. |

Documentation and code comments are evidence of intent, not proof of execution.
Deterministic tests prove contracts and local behavior, not provider quality or
real-world throughput. Historical live reports prove only the exact exercised
build and conditions. Outside competitors were reviewed through their current
official repositories and documentation; they were not installed or subjected
to AR's future common benchmark suite during this audit.

## TQ scale and shape

The inspected TQ worktree is a mature but very large historical source tree:

- 1,122 Python files.
- Approximately 120,000 Python lines under `agent/` alone.
- 101 files and approximately 47,000 lines under `tq_coding/`.
- 35 files and approximately 15,000 lines under `tq_eval/`.
- 20 files and approximately 7,700 lines under `tq_kernel/`.
- 21 files and approximately 14,900 lines under `tq_runtime/`.
- 282 registered tool decorators.
- 18 native skill files, 33 curated skill records, and 59 observed profile
  files. One generated document still reports 58 profiles, demonstrating drift.
- 572 deterministic test files and 105 live-test files.
- 43 maintained documents in `docs/`.
- 1,006 current Git status entries at inspection time.

Several central live files are hundreds of kilobytes: `remote_api/agent_runtimes.py`,
`agent/agent_loop.py`, `agent/bridge_agent.py`, `agent/agent_orchestrator.py`,
`agent/managed_operations.py`, and `agent/agent_tasks.py`. This concentration
does not make the behavior invalid, but it increases change radius, review
cost, merge conflict risk, startup coupling, and the chance that two nominally
separate authorities secretly share mutable state.

The dirty tree must be treated as valuable historical evidence. It is not a
reproducible release baseline until provenance, intended changes, generated
state, and qualification results are captured. AR must selectively re-express
the behavior through AR contracts rather than bulk-copy this tree.

## The two TQ harness generations

### 1. Live legacy product

The live product path is centered on:

- `agent/bridge_agent.py`
- `agent/agent_loop.py`
- `agent/agent_orchestrator.py`
- `agent/managed_operations.py`
- `agent/agent_tasks.py`
- `remote_api/agent_runtimes.py`
- `tools/`
- `shared/`

This is where ordinary chat, managed operations, routes, workers, tools,
strategies, memory, browser integration, media-specialist dispatch, telemetry,
and much of the web API actually live. It is feature-rich and has significant
historical repair work and live qualification behind it.

Its weakness is accumulated overlap. The bridge, agent loop, managed-operation
engine, profile/router stack, tool stack, remote runtime layer, and independent
middleware pools all make lifecycle or scheduling decisions. Correctness fixes
are often present, but are distributed throughout a large surface.

### 2. Strict event-sourced candidate

The newer path is centered on:

- `tq_kernel/`: event storage, projections, idempotency, task/lease state,
  backups, and service boundaries.
- `tq_runtime/`: normalized providers, policy, approvals, effects and receipts,
  storage, artifact authority, write gateway, context, and coordination.
- `tq_coding/`: a restartable worker-oriented coding workflow with bounded
  planning, execution, verification, repair, and review.

This path embodies the direction AR needs: append-only events, server-derived
identity, lease fencing, cancellation semantics, fail-closed approvals,
immutable artifacts, observed write receipts, deterministic projections, and
restart recovery.

However, repository references show this stack mainly behind its own tests,
scripts, evaluator subject adapter, and coding workflow entry points. The main
live bridge reuses selected ideas and artifacts, but does not run every ordinary
chat and managed operation through this one kernel. Calling it “the TQ runtime”
without that qualification hides the integration gap.

### Transfer consequence

AR should use the strict generation as architectural material and the live
generation as behavioral material. It must not preserve two generations.
Every transferred live behavior should be made a client of one AR event,
authority, scheduler, resource, context, evidence, and lifecycle system.

## What TQ has now

### Capability assessment

| Area | Evidence status | What is actually present | AR transfer decision |
|---|---|---|---|
| Ordinary chat vs durable work | **Proven live** | Normal conversation is distinct from explicitly started managed operations. Expensive durable work is not silently inferred from every chat. | Preserve the distinction and make both clients of one session/operation graph. |
| Managed-operation lifecycle | **Proven live** | Planning, ready, running, reviewing, repairing, blocked, stopped, completed, detach/rejoin, steer, pause, resume, stop, budgets, stagnation, and restart continuation. | Preserve semantics; re-express on the AR kernel. |
| User start authority | **Proven live** | A drafted contract can require explicit Start before durable execution. | Keep as a non-negotiable public authority boundary. |
| Operation contract | **Proven live** | Objective, deliverables, constraints, non-goals, decisions, open questions, acceptance checks, paths, dependencies, waves, and review gates. | Keep and extend to non-code/media/install/self-build operations. |
| Fresh supervisor turns | **Proven live** | Bounded backend conductor turns continue independently of browser presence and avoid relying on one ever-growing prompt. | Keep, but derive each projection from canonical events. |
| Workers and assignment ownership | **Proven live** | Owned workers receive bounded assignments, exact paths, constraints, expected evidence, and verification. | Keep; unify with durable addressable agents and the global scheduler. |
| Native Codex/Grok workers | **Proven live** | Disposable branch/mirror execution, observed deltas, exact assignment IDs, cancellation and late-result rejection, route/skill constraints. | Adapt as optional execution adapters; never make either CLI mandatory. |
| Evidence receipts | **Proven live** | Server-attributed actions, command evidence, artifacts, hashes, and stale-verification invalidation after overlapping writes. | Preserve in one evidence ledger and write gateway. |
| Exact verification | **Proven live** | Deliverable/checklist-linked verification and bounded repair loops exist. | Preserve; verification freshness must be kernel-enforced. |
| Independent review | **Proven live** | Reviewer committees, model diversity controls, required/recommended findings, suggested tasks, advisory backlog, and convergence controls. | Keep; reviewers must remain independent and completion-gating when required. |
| Completion authority | **Proven live** | Workers do not declare global completion; the owning orchestrator does so against evidence. | Keep as a kernel invariant. |
| Git publication | **Proven live** | Operator-gated publication can pin base, branch, files, hashes, and verify the resulting ref. | Keep as an optional effect with approval and receipts. |
| Provider and model routes | **Proven live** | llama.cpp variants, vLLM, LM Studio, hosted endpoints, and native CLI paths with qualification and fail-closed route constraints. | Consolidate behind typed execution adapters and current component state. |
| Endpoint sequence capacity | **Implemented / live-used** | `agent/sequence_slot_pool.py` manages endpoint slots and backpressure. | Feed this into the global broker; do not leave it as a model-only island. |
| Fleet qualification | **Proven live** | Qualified vs auxiliary routes, live probes, context/capability semantics, endpoint load placement, and local model management. | Preserve qualification doctrine; port only current AR-needed engines. |
| Tool registry and routing | **Proven live** | Large typed tool catalog, profiles, permissions, request relevance, mandatory floors, schema budgets, and lazy discovery. | Keep the routing ideas; sharply reduce default schema/tool surface. |
| Skills | **Implemented / partially proven** | Maintained, native, curated, and learned skill classes with trust and admission concepts. | Use one versioned capability/skill package contract with provenance and rollback. |
| Workspace intelligence | **Implemented** | SQLite/FTS index, symbols, relations, bounded search, incremental refresh, and workspace checkpoints. | Preserve as one queryable AR implementation/capability graph. |
| Session transcript | **Proven live** | Canonical SQLite conversation records, restore, session state, and recovery paths. | Preserve data, replace multiple model-working projections with one projector. |
| Session/workspace/memory graph | **Implemented, integration still maturing** | Append-only events, FTS/keyset access, fresh/sterile/fork/resume modes, workspace promotion, reviewed memories, and control metadata are documented and tested. | Make this the one AR session/agent/operation graph, not a parallel subsystem. |
| Context compaction | **Partial and fragmented** | Manual `/compact`, automatic overflow handling, durable-operation summaries, and restore-time in-memory trimming all exist with different rules. | Replace with one loss-audited projection/compaction engine. |
| Parallel task workflows | **Implemented / selectively live** | Workflows, conditional steps, parallel branches, retries, worker waves, and endpoint concurrency exist. | Replace local pools with dependency-ready scheduling through one broker. |
| Speculative execution | **Implemented / experimental** | Safe-listed read-only tool speculation can begin before the model requests the result. | Retain only after benchmarked hit rate, cancellation cost, and privacy policy. |
| Reasoning strategies | **Implemented / experimental** | Flat ToT, committee, debate, blackboard, lead-team, dual-system, planner/executor/auditor triad, and skill forge are callable tools/API surfaces. | Treat them as policies evaluated by workload, not feature switches marketed as intelligence. |
| Browser and canvas | **Proven live in bounded paths** | Web automation, browser evidence, artifact/canvas surfaces, and specialist flows exist. | Migrate behind AR tools, ingress, artifacts, and logging. UI comes later with notice. |
| Typed artifact compiler | **Implemented** | Typed artifact schemas, compilation/validation, LSP/AST/hashline editing ideas, and guarded workflows exist. | Preserve the contract-first compiler and make it a generic artifact authority. |
| Trajectory capture | **Implemented** | JSONL trajectories, outcomes, tool steps, receipts, and export/evaluation inputs exist. | Normalize into AR's event/evidence lake with privacy and retention controls. |
| PRM | **Partial / experimental** | A pure-NumPy logistic model uses hand-engineered features; training labels tool steps from trajectory-level success/failure. Heuristic fallback remains. | Do not treat as reliable credit assignment; benchmark and redesign labels. |
| LoRA improvement loop | **Partial / operator-assisted** | Training-data preparation, registry, external training expectation, A/B gauntlet, and activation bookkeeping exist. | Keep as optional research infrastructure, not a core self-build mechanism. |
| Learned skills | **Partial / unproven corpus** | Admission, provenance, and rollback ideas exist, but the inspected assessment found no active learned rows. | Prove a real success/failure replay corpus before automatic promotion. |
| Self-development procedure | **Proven once, not productized** | TQ can inspect and repair itself through a maintained bounded workflow; one Canvas/browser repair completed the loop. | Elevate to a transactional AR product capability under a guardian. |
| Runtime toolmaker | **Experimental and disabled** | `agent/agent_toolmaker.py` can write/import candidate Python only when `TQ_TOOLMAKER_ENABLE=1`; tests enforce deny-by-default. | Do not copy live-code injection as AR's self-build design. |
| Self-improvement scheduler | **Experimental and disabled** | `agent/self_improvement_scheduler.py` joins PRM training and optional LoRA comparison; default is off and LoRA work remains operator-dependent. | Separate model learning from feature self-building and gate each independently. |
| Telemetry and budgets | **Implemented** | Token, cached-token, tool, schema, route, skill, TTFT, latency, GPU, and cost signals are broadly present. | Consolidate into one correlated AR observability model and enforce budgets, not only record them. |
| Shutdown/lifecycle repairs | **Implemented across components** | Many executors and daemons have explicit close/atexit fixes and bounded shutdown logic. | Replace component-local ownership with one supervisor process registry and containment proof. |

The CrimeRave managed-operation report is especially important historical
evidence: it records a completed 40-of-40 operation with three reviewers and a
browser qualification. This proves that the managed-operation design can carry
a large real workload. It does not prove that every newer TQ subsystem was on
that same execution path or that the result is reproducible from the current
dirty tree without reconstructing its exact build.

## What was visibly in progress

The following work is real enough to preserve, but must not be misreported as
fully unified or production-proven:

1. **The strict kernel/runtime/coding replacement.** This is the clearest next-
   generation harness architecture in TQ. It appears intended to replace
   implicit mutable behavior with events, projections, leases, policies,
   receipts, immutable artifacts, and a write gateway.
2. **One session/workspace/memory graph.** The current session architecture is
   much more advanced than earlier roadmap text, but older typed-artifact
   planning still calls portions deferred. The disagreement is document drift,
   not proof that both are current authorities.
3. **Advanced reasoning policies.** The modules are more than notes, but several
   intentionally ship as MVPs: ToT is flat best-of-N rather than a tree search;
   committee execution was documented as sharing one endpoint; blackboard and
   triad behavior have bounded or non-gating semantics. Auto reasoning
   explicitly does not silently select these strategies.
4. **Model-learning infrastructure.** Trajectories, PRM, LoRA preparation,
   evaluation, and a scheduler form an experimental research loop. The PRM's
   trajectory-level labels give weak step credit, LoRA training is external,
   and autonomous scheduling is opt-in.
5. **Tool and skill learning.** The trust model is thoughtful, but actual learned
   corpus adoption and repeatable benefit remain unproved.
6. **Self-development.** The workflow has one meaningful success, but the final
   guardian-controlled immutable candidate, promotion, restart, health check,
   rollback, and original-objective resumption loop is still not a product
   authority.
7. **Sandbox backends.** Local restrictions and worktree/mirror mechanisms
   exist, while Modal and Daytona adapter surfaces in TQ remain stubs or
   incomplete integrations. Some native read-only routes can degrade from
   stronger isolation and rely on narrow tool profiles as mitigation.
8. **Six shadow dashboards.** Model Meter, Model Training Workbench, Operations
   Governance Console, Incident Command Center, Evaluation and Regression Lab,
   and Context and Memory Observatory exist in `isolated_side_work`. They are
   local, fixture-backed, disconnected prototypes. Their information design is
   a donor; their Node applications, ports, and dependency trees are not.

## The most important TQ defects and limits

### 1. No single execution authority

The legacy live harness and strict candidate coexist. A repair in one does not
automatically govern the other. AR would reproduce the worst kind of technical
debt if it copied both and called one “chat” and the other “operations.”

Required AR correction: every chat turn, durable operation, child agent,
installer, inference job, media job, verifier, and self-build action emits to
and derives state from one canonical event/authority layer.

### 2. Context and compaction are fragmented

`agent/agent_compact.py` explicitly states that manual `/compact` and automatic
overflow handling have similar shape and “will converge in a future cleanup
pass.” They currently use different selection and approximation rules. Manual
compaction uses a fixed recent-message policy, approximate character-based
token estimation, bounded middle-message formatting, and injects a synthetic
summary message.

`agent/agent_loop.py` has the stronger automatic overflow path: it uses the
working context limit, includes tool schemas in accounting, preserves semantic
messages if summarization fails, and truncates tool results rather than blindly
dropping the whole history. Its summary input is still bounded and can lose
middle detail.

`agent/bridge_agent.py::_compact_history_for_memory` adds a third behavior. It
keeps at most 200 messages by default and then enforces a default aggregate
262,144-character in-process budget. It is used for restore and working-context
persistence. The canonical transcript may remain in SQLite, but information
outside this model-facing cache can disappear from continuation unless an
adequate semantic checkpoint already captured it.

Required AR correction: one deterministic context projector must own ordinary
chat, operations, restore, fork, compaction, handoff, and child context. Every
omission must be classified, auditable, recoverable from canonical events, and
covered by oversized-history and adversarial-middle tests.

### 3. Resource control is useful but local

TQ has endpoint sequence slots, per-port semaphores, fleet load admission for
VRAM and host RAM, index/search I/O guards, download limits, cgroups/nice use,
and multiple worker pools. `shared/budget_ledger.py` records tokens, cost, and
VRAM. `agent/agent_context.py` carries a resource budget identity.

These do not amount to one admission authority. The budget ledger accounts; it
does not globally reserve and arbitrate. The context budget is described as
scaffolded. CPU, RAM, VRAM, GPU compute, processes, disk I/O, network, provider
rate limits, provider cost, model slots, builds, media jobs, and foreground
latency are not jointly scheduled.

Required AR correction: one broker performs atomic multi-resource admission,
short renewable leases, fencing, fairness, priority, backpressure, cancellation,
and recovery. Interactive chat, cancellation, shutdown, and guardian recovery
receive protected capacity that background builds cannot consume.

### 4. Concurrency is not a global ready-frontier scheduler

TQ can parallelize worker/reviewer waves, strategies, workflows, endpoint calls,
downloads, probes, searches, and evaluation. It also owns many independent
`ThreadPoolExecutor` instances and semaphores. Managed operations use bounded
waves and one active operation lease, while multiple operation lanes default to
a small configured count.

The result is concurrency without one global view of dependencies, priorities,
resource commitments, and critical path. Raising individual worker counts can
increase contention, cold loads, context pressure, or verification invalidation
instead of increasing completed work.

Required AR correction: schedule the dependency-ready DAG frontier, reserve all
needed resources before dispatch, prefer critical-path and latency-sensitive
work, coalesce compatible loads, and dynamically reduce concurrency when
thrashing. Parallelism is a means; verified wall-clock completion is the metric.

### 5. Self-building is not yet a transaction

The toolmaker edits live runtime code after an environment gate. The self-
development procedure relies on disciplined behavior. The model-improvement
scheduler optimizes PRM/LoRA artifacts rather than building product features.
None owns the complete product update transaction.

Required AR correction: self-building always occurs in an isolated candidate
workspace against an immutable base. It produces a reviewed plan, exact diff,
tests, independent review, package/SBOM/provenance, immutable candidate build,
transactional promotion, guardian restart, readiness and behavior checks, and
automatic rollback. The original user objective resumes only after the new
capability is healthy. Direct mutation of the running trusted build is not the
normal path.

### 6. Learning signals are weak or unproved

The current PRM can label every tool step according to the final trajectory
outcome. A successful trajectory can contain poor steps and a failed trajectory
can contain excellent ones, so this is not strong process supervision. The
heuristic fallback, disabled scheduler, external LoRA training, and empty active
learned-skill corpus found by the prior assessment all limit the claim.

Required AR correction: capture step-local verifier evidence, counterfactual
repairs, reviewer findings, resource cost, latency, regressions, and user
acceptance. Promote learned policies only through shadow evaluation, held-out
tasks, safety gates, canaries, and rollback. `eleurent/rl-agents` is research
input for planning and budgeted decision policies, not a core runtime package.

### 7. Strategy names exceed current proof

Flat best-of-N is useful, but is not a complete Tree of Thoughts search. A
committee using one endpoint does not prove provider or model diversity. An
auditor signal that does not gate output is not an enforced quality gate.
Deterministic tests show implementation stability, but do not prove a strategy
beats a simpler baseline on neutral workloads.

Required AR correction: every strategy is a versioned scheduling policy with a
declared cost envelope and eligible task classes. It is promoted only when a
common benchmark shows an improvement in quality-adjusted time or cost.

### 8. Reproducibility and documentation drift

The inspected worktree has 1,006 status entries. Generated inventories disagree
about profile count. Older roadmaps still describe work as deferred that newer
documents call implemented. Stock and BUUN llama.cpp source/build state was
reported drifted. The donor Python and VHDX topology are historical and do not
meet AR's fresh distro doctrine.

Required AR correction: exact source revision, lock, component digest, model,
route, prompt/policy version, schema version, build identity, test receipts,
and runtime environment must be present in every qualification and release.

### 9. Performance has not reached the stated target

TQ's own assessment scored steady-state performance higher than cold start and
reported provider delays and sequential verification on large work. A small
native-to-local handoff was measured at roughly 103 seconds. A historical
supervisor turn reached a former 900-second boundary without durable action.
Startup SDK/update and bridge initialization remain expensive. Oversized
recovery behavior still needs stronger qualification.

Required AR correction: measure, budget, and regress queue time, routing time,
context construction, resource acquisition, cold model load, time to first
token, tool time, verification time, artifact publication, and total time. A
single end-to-end number is insufficient to locate or prevent regressions.

### 10. Security and isolation are incomplete as a common policy

TQ contains approvals, tool permissions, URL protections, worktree/mirror
isolation, policy ideas, and strict candidate runtime effects. But sandbox
coverage varies by route, plugins/skills can be trusted code, and provider or
native execution paths do not share one complete effect policy.

Required AR correction: one effect policy covers file, process, network,
credential, model, provider, browser, package, Git publication, and external
account actions. Sandboxes are selected by task risk, not by which adapter was
convenient to implement first.

## Current Agent Rocko harness state

AR does not yet have TQ parity, and it should not pretend to. It has a clean and
valuable foundation-level transfer:

- Typed operation authority.
- Assignment ownership.
- Evidence authority.
- Verification authority.
- Independent review authority.
- Steering and cancellation.
- Retained-agent and mailbox state.
- Checkpoints.
- One repository-operation vertical slice.
- Structured operation logging.
- Optional-component catalog, planning, state, and a transactional executor.
- A current portable Linux rootfs and one Python baseline.

Functional donor work has also started outside the harness: a TTS gateway and
qualified SpeechT5 path, MiniMax Music 3, Omni placement/resource limits, and
VME project persistence. These prove selective adaptation into AR ownership.

What AR still lacks for a complete harness includes:

- Real model/provider execution through the AR authorities.
- The complete ordinary-chat-versus-explicit-durable-operation user flow.
- A canonical append-only event kernel and projections beneath every live path.
- Durable recursive master/sub-orchestrator identities and direct messaging.
- A single context projection, compaction, fork, restore, and handoff engine.
- The global dependency-ready scheduler and multi-resource broker.
- A complete tool/skill/capability registry with permissions and lazy schemas.
- Broader workspace graph and implementation self-map.
- Production sandbox and effect policy across all adapters.
- Full evidence/write gateway integration for every mutation.
- Production provider qualification, routing, cost, privacy, and fallback policy.
- Transactional product self-building under an independent guardian.
- A benchmarked experience-replay and learned-policy promotion loop.
- Headless SDK/RPC/event-stream surfaces backed by the same authority.
- Common benchmark proof against the named competitors.

The correct status remains: **the core authority/state skeleton is partially
complete; production harness parity and the superior AR architecture are not.**

## Principal outside harnesses to beat

The narrowed principal set is Hermes Agent, pi, and Prime Agent. TQ is the donor
baseline, not an outside rival.

### Hermes Agent

Current official Hermes documentation emphasizes a closed learning loop,
agent-curated cross-session memory, autonomous skill creation and refinement,
isolated subagents, many communication surfaces behind one messaging gateway,
scheduled automations, voice, MCP, agentskills-compatible skills, multiple
terminal backends, trajectory export, and RL integration.

Strong ideas AR should absorb:

- A single agent core across CLI, desktop, and messaging surfaces.
- User-facing memory and skills that improve across sessions.
- Broad but controlled MCP and open-skill interoperability.
- Isolated local, Docker, SSH, and remote/serverless execution choices.
- Delegation that makes parallelism available to ordinary users.
- Scheduled operation delivery to the surface where the user lives.
- A setup/doctor experience that can explain missing capabilities.

How AR must improve on the idea rather than copy it:

- Learning promotion must require explicit provenance, held-out evaluation,
  safety policy, reversible versions, and failure replay.
- Every surface must use the same AR operation, evidence, resource, and context
  authorities rather than merely the same conversational loop.
- AR's local inference, media, TTS, ComfyUI, project, install, and self-build
  jobs must be first-class capabilities under one broker.
- “Self-improving” and “self-building” must be separate, precisely evidenced
  claims. Changing a memory or skill is not equivalent to shipping a feature.

Official sources:

- <https://github.com/NousResearch/hermes-agent>
- <https://github.com/NousResearch/hermes-agent/blob/main/website/docs/index.mdx>

### pi

Current pi is intentionally a compact, self-extensible agent harness and
toolkit: a unified multi-provider API, small agent core, differential-rendering
TUI, coding agent, typed telemetry contracts, extensions, skills, themes, SDK
surfaces, and reproducible standalone releases. Its documentation is explicit
that host permission isolation is not built in and recommends external
containerization/sandbox patterns.

Strong ideas AR should absorb:

- Keep the model-facing core small and make extension points excellent.
- Treat TUI, provider API, agent core, and telemetry as reusable packages.
- Make sessions and behavior inspectable enough that the agent can explain its
  own harness.
- Build standalone artifacts from exact source and dependency snapshots.
- Pin and review dependency changes and smoke-test release installs.

How AR must improve:

- AR needs built-in product authority for approvals, effects, resources,
  durable operations, recovery, and self-building rather than requiring every
  deployment to assemble them externally.
- Extensibility must not bypass the one Python/dependency/component doctrine or
  expand the model's active schema without routing and budgets.
- AR must serve far more than code while preserving pi's small-core discipline.

Official sources:

- <https://github.com/earendil-works/pi>
- <https://github.com/badlogic/pi-mono> (historical repository/lineage)

### Prime Agent

Prime Agent is currently the closest architectural pressure test for AR's
durable multi-agent direction. Its official docs describe a persistent IPython
control environment, prompt-as-variable RLM programming, immediately admitted
recursive subagents, durable parent-scoped child registries, direct agent
messages, daemon-backed detach/reattach, passivation, goals, heartbeats,
schedules, bounded autonomous mode with optional quality gates, supplemental
continual-harness refinement with snapshots, packages, and JSON/RPC/ACP modes.

Strong ideas AR should absorb:

- Agents are durable, addressable runtime entities, not anonymous one-call
  helpers.
- Child handles return on admission so parallel work does not block the parent.
- Agent families, messages, goals, schedules, and retained state survive
  compaction and restart.
- Idle agents can passivate and reload so memory follows the active frontier.
- A small programmatic tool surface can compose complex operations.
- Continual-harness changes remain supplemental, reviewable, and reversible;
  the immutable base prompt is not casually rewritten.
- JSON, RPC, and ACP make the same harness usable headlessly.

How AR must improve:

- Prime's IPython kernel is explicitly not a security sandbox. AR needs one
  risk-aware effect and sandbox authority.
- AR's scheduling must jointly govern model slots, GPUs, media jobs, builds,
  provider limits, cost, and interactive latency, not only agent lifecycles.
- AR must allow deliberate private, parent-only, team-shared, project-shared,
  and user-shared context rather than relying only on a fixed family reach.
- AR's self-building must deliver immutable candidate binaries/rootfs changes,
  guardian promotion, health verification, rollback, and objective resumption,
  not only supplemental harness refinements.
- Completion and autonomous continuation must always remain tied to exact
  acceptance evidence; a time or token limit is not success.

Official sources:

- <https://github.com/PrimeIntellect-ai/prime-agent>
- <https://github.com/PrimeIntellect-ai/prime-agent/blob/main/packages/coding-agent/docs/rlm.md>
- <https://github.com/PrimeIntellect-ai/prime-agent/blob/main/packages/coding-agent/docs/rlm-runtime.md>

## Secondary idea donors

These are not equal principal architecture targets, but current official
surfaces contain ideas AR should evaluate:

| Project | Useful idea donor | AR improvement requirement |
|---|---|---|
| OpenHands | Composable software-agent SDK, agent server, multiple agents, Docker/cloud workspaces, event stream, browser/terminal/Jupyter runtime. | One local-first AR ingress and broker must cover code plus all creator workloads; sandbox policy cannot require a cloud product. |
| OpenCode | Terminal/desktop reach, plan/build separation, general subagent, provider breadth, project configuration. | Add durable operation/recovery/evidence semantics beneath the UX; do not confuse provider count with route qualification. |
| goose | Fast portable Rust surfaces, desktop/CLI/API, 15+ providers, ACP routes, 70+ MCP extensions. | Preserve open interoperability while enforcing AR capability permissions, resource admission, dependency policy, and audit receipts. |
| Cline | Shared agent core across CLI/IDE/SDK, plan/act, checkpoints, headless JSON, MCP, teams, schedules, chat connectors, worktree-backed Kanban dependencies. | Bring the same reach into one AR authority and prove automatic DAG/resource decisions beyond a task board. |
| Aider | Graph-ranked repository map, tight Git diff/undo workflow, architect/code modes, automatic lint/test repair. | Generalize repository relevance to a live implementation/capability graph and replace automatic Git mutation with user-configurable publication authority. |
| Agent Zero | Full Linux container, real desktop and annotated browser, project isolation, profiles/presets, subordinate agents, plugins, MCP and A2A. | AR is itself a lean distro; integrate desktop/media control without copying a second full container or allowing extension trust to bypass policy. |
| Qwen Code | Interactive/headless/IDE/SDK/experimental daemon surfaces, multi-protocol providers, subagents, Unix-style composition. | Make daemon sharing durable and governed, keep model families interchangeable, and retain AR's one ingress and evidence model. |
| Continue | Source-controlled agent checks enforced as CI status checks. | Make acceptance policies reusable across local operations, self-build qualification, and CI while keeping exact verifier receipts. |
| Open Interpreter | General computer execution through a simple code interface. | Provide strong default isolation, approvals, and effect receipts; unrestricted local `exec()` is not an acceptable product authority. |

Official sources:

- <https://github.com/OpenHands/OpenHands>
- <https://github.com/anomalyco/opencode>
- <https://github.com/aaif-goose/goose>
- <https://github.com/cline/cline>
- <https://github.com/Aider-AI/aider>
- <https://github.com/agent0ai/agent-zero>
- <https://github.com/QwenLM/qwen-code>
- <https://github.com/continuedev/continue>
- <https://github.com/OpenInterpreter/open-interpreter>

Roo Code and Trae Agent remain secondary/historical references from earlier
plans. LangGraph, AutoGen, and CrewAI remain useful implementation-framework
references, not equal end-user harness products in the narrowed comparison.
Codex and Grok are optional execution routes. They are not harness competitors
that define AR's architecture.

## What “Speed is King; Quality is God” requires

This phrase is not permission to race every possible task or to skip checks.
It defines an ordering:

1. Maximize the speed of producing the **verified accepted result**.
2. Never trade away acceptance correctness, user authority, evidence freshness,
   safety, or recoverability to make an unverified result appear faster.

### Required scheduler behavior

The AR scheduler must:

- Materialize work as a dependency DAG with explicit acceptance and resource
  requirements.
- Continuously compute the dependency-ready frontier.
- Estimate CPU, RAM, GPU, VRAM, process, disk I/O, network, model-slot, provider
  rate, token, cost, and exclusive-workspace requirements.
- Atomically reserve the complete resource set before dispatch.
- Use short renewable leases and fencing so stale workers cannot publish.
- Prioritize the critical path while preserving fairness across users,
  sessions, teams, and operations.
- Reserve protected foreground and recovery capacity.
- Coalesce jobs that can safely share a loaded model or warm runtime.
- Prevent incompatible GPU/model loads from evicting each other repeatedly.
- Apply backpressure before queues become memory or latency failures.
- Support cooperative preemption, cancellation, pause, and deterministic late-
  result rejection.
- Dynamically lower concurrency when contention reduces verified throughput.
- Run verification as soon as its evidence frontier is ready, not only after
  every unrelated task finishes.
- Recompute the plan when a result, failure, steer, resource change, or user
  decision invalidates assumptions.

### Required latency and throughput measurements

Every operation class must record cold and warm p50, p95, and p99 for:

- ingress-to-admission time;
- planning and routing time;
- context/query construction time;
- queue time;
- resource acquisition time;
- process or sandbox startup;
- model cold load and warm reuse;
- time to first token or first progressive artifact;
- model generation;
- tool execution;
- verification and review;
- artifact publication;
- cancellation and shutdown;
- restart recovery;
- total time to accepted completion.

Also record throughput, peak and retained RAM/VRAM, GPU utilization, I/O,
network, tokens, provider cost, cache hit rate, speculative hit/waste rate,
worker idle time, retry work, invalidated verification, and orphaned work.

### Required quality invariants

- Acceptance checks are explicit before execution when the work is durable.
- The worker that created an artifact cannot be the only completion judge.
- Verification refers to the exact artifact hash and becomes stale after an
  overlapping mutation.
- Required review findings block completion until repaired or explicitly
  resolved by the user-authorized authority.
- A budget expiry, model final answer, worker success claim, empty queue, or
  lack of recent errors is never sufficient evidence of completion.
- Progressive previews may arrive early, but are labeled provisional until
  their appropriate checks pass.
- Every optimization is evaluated against quality-adjusted elapsed time and
  resource cost. A faster failure or lower-quality answer is a regression.

## The required Agent Rocko self-aware and self-building loop

“Self-aware” means AR can inspect an accurate, queryable model of its current
build and authority. “Self-building” means AR can safely add or change product
capability through the same governed engineering process it would use on an
external project. It does not mean unconstrained live self-modification.

### Self-awareness inventory

AR must be able to answer, from current authoritative data:

- Which build, source revision, schemas, component versions, and locks are
  running?
- Which capability implements a user request, and through which ingress route,
  tool, adapter, files, dependencies, models, tests, and permissions?
- Which capabilities are installed, available to install, blocked, degraded,
  obsolete, or awaiting update?
- Which Python/system/native dependencies are shared, optional, or approved
  compatibility exceptions?
- Which processes, ports/sockets, GPUs, models, operations, agents, workspaces,
  artifacts, and leases are currently owned?
- Which tests and benchmarks qualify the running capability and what exact
  hashes did they verify?
- Which plans, user decisions, failures, reviews, and prior repairs are relevant
  to a requested change?
- Which guardian-known build is the last healthy rollback target?

This requires an incrementally maintained implementation graph, capability
registry, component state, event ledger, artifact index, and build manifest.
It must be queryable without loading the full repository into a model context.

### Self-build transaction

When the user requests a missing feature, AR must:

1. **Recognize and explain the gap.** Distinguish missing, disabled, not
   installed, unqualified, misconfigured, permission-denied, and truly new.
2. **Draft a bounded change contract.** Record objective, acceptance, affected
   capabilities, files, dependencies, resources, risks, non-goals, rollback,
   user decisions, and whether restart or an expensive build is required.
3. **Obtain required authority.** Explicitly confirm costly downloads/builds,
   privileged effects, external account actions, publication, or material
   changes in scope.
4. **Create an isolated candidate workspace.** Bind it to an immutable source
   and runtime base; preserve the user's dirty state.
5. **Schedule implementation.** Use dependency-ready workers with exact
   ownership and resource reservations. No worker writes outside its assigned
   candidate scope.
6. **Capture every effect.** Route writes, commands, downloads, builds, package
   changes, tests, and artifacts through policy and evidence receipts.
7. **Verify locally.** Run targeted tests, static checks, security checks,
   dependency qualification, representative runtime execution, and relevant
   performance regressions.
8. **Review independently.** Required findings create repair tasks; the author
   does not waive them.
9. **Assemble an immutable candidate.** Produce exact manifest, dependency
   locks, hashes, SBOM/provenance, migrations, health checks, and rollback
   instructions.
10. **Promote transactionally through an independent guardian.** The running AR
    process cannot be the final authority over replacing itself.
11. **Restart safely and verify identity/readiness/behavior.** Prove the new
    build, ingress, operation store, component state, process ownership, and the
    requested feature.
12. **Rollback automatically on failure.** Restore the last healthy build and
    preserve diagnostics and the failed candidate for bounded analysis.
13. **Resume the original objective.** Reconstruct the user's task from durable
    operation state and use the newly qualified feature.
14. **Learn cautiously.** Record reusable procedures and failure lessons as
    candidates; promote them only after repeated or independently verified
    value.

The guardian must be a small native process independent of the replaceable AR
runtime. It owns exact build activation, health deadlines, process containment,
rollback, safe mode, and handoff records. The self-building agent proposes and
proves; the guardian promotes and can reverse.

## Target AR harness architecture

The following authorities should be separate modules but one coherent runtime:

1. **Unified ingress and identity.** HTTP, streaming, WebSocket/realtime, CLI,
   SDK, and future UI map to one authenticated request/operation identity.
2. **Canonical event kernel.** Append-only accepted events, idempotency keys,
   causal links, schema versions, projections, backups, and corruption checks.
3. **Session/agent/operation graph.** Durable addressable roots, children,
   teams, objectives, inboxes, schedules, workspaces, privacy/share scopes,
   budgets, and passivation.
4. **Context projection engine.** One authority for selection, compaction,
   memory retrieval, working variables, forks, handoffs, restoration, and loss
   receipts.
5. **Planner and DAG authority.** Versioned task graph, dependencies,
   acceptance, estimates, decisions, repair edges, and critical path.
6. **Global scheduler and resource broker.** Admission, priority, fairness,
   leases, fencing, protected capacity, warm pools, preemption, and placement
   across all workload types.
7. **Provider/execution adapters.** vLLM, llama.cpp variants, LM Studio,
   hosted APIs, Codex/Grok, browsers, sandboxes, media engines, installers, and
   remote nodes behind typed capability contracts.
8. **Effect policy and workspace gateway.** File, process, network, credential,
   package, model, Git, browser, and external-account authority with receipts.
9. **Artifact/evidence/verification/review authority.** Immutable artifacts,
   hash binding, freshness invalidation, independent review, repair, and final
   acceptance.
10. **Capability/tool/skill registry.** Lazy discovery, permissions, schema and
    context budgets, versions, dependencies, provenance, qualification, and
    rollback.
11. **Implementation and knowledge graph.** Symbols, relationships, docs,
    runtime ownership, build identity, dependency graph, and current capability
    map.
12. **Component and model manager.** Lean optional installs, shared dependency
    groups, transactional updates, dormant runtime state, compatibility
    exceptions, and explicit expensive-work consent.
13. **Self-build and release authority.** Candidate workspaces, qualification,
    immutable builds, provenance, guardian promotion, rollback, and resume.
14. **Observability and diagnostic authority.** Structured operation log,
    metrics, traces, resource sampling, bounded stdout/stderr, redaction,
    retention, diagnostic bundle, and build correlation.
15. **Surface adapters.** Chat, operation console, creator workspaces, CLI/TUI,
    SDK/RPC/events, and future dashboards. Surfaces project authority; they do
    not own it.

SQLite is a reasonable local-first kernel store, but its journal mode and write
topology must be benchmarked under AR's target concurrency. TQ's strict kernel
uses a conservative serialized configuration. AR should change that only after
crash, power-loss, backup, corruption, and high-concurrency qualification, not
because WAL is fashionable.

## TQ behavior to keep, adapt, or reject

### Keep as product behavior

- Explicit Start for durable work.
- Ordinary chat remains lightweight.
- Bounded fresh supervisor turns and backend continuation.
- Contracts, decisions, non-goals, acceptance, and user steering.
- Owned workers and durable addressable agents.
- Independent verification/review and orchestrator-only completion.
- Server-attributed receipts and stale-evidence invalidation.
- Route qualification and fail-closed capability constraints.
- Operator-gated publication.
- Restart recovery, cancellation, late-result rejection, and budget limits.
- Workspace indexing, typed artifacts, skills, and lazy tool discovery.
- Trajectory/evaluation evidence and optional strategy experimentation.

### Adapt into one AR authority

- `tq_kernel`/`tq_runtime`/`tq_coding` semantics.
- Managed-operation state and supervisor behavior.
- Session/workspace/memory graph.
- Endpoint slots, fleet placement, I/O guards, budget ledger, and process
  lifecycle into the global broker.
- Tool/profile/skill registries into one capability package model.
- Browser, canvas, creator, model, and native CLI adapters.
- PRM, LoRA, and experience replay into a held-out evaluation program.
- TQ self-development into the guardian-controlled self-build transaction.

### Do not copy as final architecture

- The giant legacy monolith files.
- Multiple context compaction and restore policies.
- Independent worker pools and semaphores without global admission.
- Live runtime Python injection as ordinary self-building.
- Donor Python, donor venv, VHDX, ports, or duplicated dependency topology.
- Strategy names without measured routing advantage.
- Stub cloud sandboxes described as available production execution.
- Six disconnected shadow dashboard applications.
- Fixture data or deterministic unit tests presented as live product proof.
- Unqualified learned skills or automatic model promotion.

## Dependency-ordered harness roadmap

This is the recommended harness sequence. It intentionally advances in
vertical slices and can transfer real donor capability as each authority is
needed.

### H0 — Freeze the harness invariants and benchmark corpus

- Approve the authority boundaries in this audit through an ADR set.
- Define event, identity, causal, lease, evidence, artifact, completion, and
  context-loss invariants.
- Capture reproducible TQ golden behaviors and failure cases before migration.
- Build the first common benchmark corpus: coding, research, browser, install,
  TTS, image/media, long-running, recovery, cancellation, and self-build.
- Record current AR baseline latency/resource/quality numbers.

Exit gate: every later slice has a common way to prove faster, higher-quality,
or more capable behavior without weakening authority.

### H1 — Put real chat and model execution on one kernel

- Implement canonical events/projections for sessions, turns, operations,
  agents, messages, decisions, and receipts.
- Integrate one real local provider and one hosted/native provider through typed
  adapters.
- Implement ordinary chat and explicit durable-operation Start through the same
  ingress and identities.
- Project one context using canonical transcript, tools, workspace graph,
  operation state, and memory.
- Prove pause, resume, steer, cancel, restart, and stale-result rejection.

Exit gate: a real model completes both an ordinary chat and a durable repository
operation through one AR authority with exact logs and restart proof.

### H2 — Global scheduling and resource control

- Add DAG frontier scheduling and atomic multi-resource reservations.
- Merge model slots, GPU placement, CPU/RAM, I/O, process, network, cost, and
  provider quotas into the broker.
- Add protected interactive/recovery capacity, fairness, fencing, preemption,
  backpressure, and leak/orphan detection.
- Integrate one media/TTS job and one optional native build so the broker is
  proven beyond coding.
- Benchmark cold/warm concurrent workloads and tune adaptively.

Exit gate: mixed chat, model, build, TTS/media, verification, and cancellation
loads remain responsive and recoverable without overcommit or orphaned work.

### H3 — Durable recursive agents, context, and knowledge

- Add addressable master/sub-orchestrators, retained workers, direct messages,
  teams, inboxes, schedules, goals, and passivation.
- Add explicit private/parent/team/project/user context visibility.
- Complete the one compaction/fork/handoff/restore engine with omission receipts
  and adversarial-middle tests.
- Complete the implementation/capability graph and bounded workspace queries.
- Add headless JSON event, RPC/SDK, and later ACP/MCP interoperability against
  the same authorities.

Exit gate: a recursive long-running operation survives detach, compaction,
process restart, agent passivation, user steering, and reattachment without
losing acceptance state or important context.

### H4 — Transactional self-building

- Implement gap diagnosis and current-build/capability introspection.
- Connect bounded change contracts to isolated workspaces, effect policy,
  scheduling, evidence, verification, and independent review.
- Build immutable candidate artifacts with locks, hashes, SBOM, migrations, and
  health checks.
- Implement the independent guardian, transactional promotion, safe restart,
  rollback, diagnostics, and original-objective resume.
- Prove a deliberately missing small feature end to end.

Exit gate: a user asks for an absent feature, AR builds and qualifies it without
mutating the running trusted build, the guardian promotes it, the feature works,
and a forced-bad candidate rolls back automatically.

### H5 — Benchmarked learning and policy selection

- Normalize trajectories, step-local evidence, reviews, failures, repairs,
  resource cost, and user acceptance.
- Evaluate `rl-agents` planning and budget ideas in an offline simulator.
- Add strategy shadowing and quality-adjusted policy selection.
- Promote skills, routing policies, context policies, or models only through
  held-out gates, canaries, provenance, and rollback.
- Re-run historical failures as regression curriculum.

Exit gate: a promoted learned artifact demonstrates statistically credible
benefit on held-out workloads and can be traced and rolled back.

### H6 — Ecosystem and product surfaces

- Complete packages/plugins, agentskills-compatible skill import, MCP, ACP/A2A
  where useful, and remote-node adapters under AR policy.
- Expose operation, agent, resource, incident, evaluation, model, training,
  context, and memory projections through the one ingress.
- Only then integrate the six isolated dashboard concepts into the one AR shell.
- Provide setup, doctor, optional-component, update, shutdown, and diagnostic
  workflows.

UI notice gate: before any visual implementation or UI code begins, tell the
user what surface is about to be built and which already-qualified backend
authority it will project.

## Common benchmark and acceptance program

AR cannot honestly claim to beat the principal harnesses until it publishes
repeatable results on equivalent hardware, models, repositories, prompts, and
network conditions. The suite should include:

### Functional workloads

- Small surgical code fix.
- Cross-module feature with migrations and tests.
- Large unfamiliar repository comprehension.
- Failure diagnosis without authorization to edit.
- Parallel independent feature branches and merge/review.
- Browser research with source evidence and a generated artifact.
- Long-running operation with detach/reattach and user steering.
- Context overflow with important evidence placed in the middle.
- Crash/restart during worker execution, verification, and artifact commit.
- Cancellation during model call, process, download, build, and media job.
- Optional component install/update/rollback.
- Local inference cold/warm routing and multi-GPU placement.
- TTS generation, ComfyUI graph operation, and VME render coordination.
- Missing-feature self-build, guardian promotion, forced health failure, and
  rollback.

### Quality measures

- Acceptance pass rate.
- Independent reviewer defect rate and severity.
- Regression rate.
- Evidence completeness and freshness.
- Recovery correctness.
- User steer compliance.
- Context retention and false-memory rate.
- Security/policy violation rate.
- Self-build rollback correctness.

### Speed and efficiency measures

- Cold/warm total accepted-completion latency, p50/p95/p99.
- Time to first useful verified output.
- Ready-frontier utilization and critical-path idle time.
- Parallel speedup versus serial baseline.
- CPU/RAM/GPU/VRAM/I/O/network peaks and area-under-use.
- Provider tokens and cost per accepted result.
- Cache/warm-pool benefit.
- Retry, invalidated, speculative-waste, and orphan-work ratios.
- Cancellation and shutdown time.

### Control and durability measures

- Start/pause/resume/steer/stop/detach/reattach correctness.
- Exact agent, operation, artifact, route, model, and build attribution.
- No completion on budget exhaustion alone.
- No stale lease, late worker, or overlapping write can publish.
- No AR-owned processes remain after shutdown.
- No unrelated distro/process is terminated.
- Every destructive or external effect has the required approval and receipt.

## Immediate decision

The next TQ-to-AR implementation should not be a bulk source transfer and should
not be a UI. It should begin H0 and H1 as one bounded vertical slice:

1. Freeze the canonical harness event/identity/projection invariants.
2. Select and adapt the minimum strict TQ kernel/runtime behavior needed.
3. Put one real model/provider execution behind AR's current ingress,
   operation, assignment, evidence, verification, review, steering,
   cancellation, checkpoint, and logging authorities.
4. Prove both lightweight chat and explicitly started durable work against the
   same session and context projection.
5. Add the first mixed-load measurements that will constrain the scheduler and
   global resource broker in H2.

This creates a working spine that subsequent TQ behavior and TTS/Omni/VME
capabilities can join. It also exposes integration mistakes early, before AR
inherits TQ's split-authority and local-concurrency debt.

## Local evidence index

Primary AR governing and status files:

- `START-HERE-FULL-BUILD.md`
- `CURRENT-USER-DIRECTIVES.md`
- `docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md`
- `docs/research/design/AGENT-ROCKO-MENTOR-ASSESSMENT-AND-BUILD-PLAN.md`
- `docs/research/design/DEEP-DIVE-ASSESSMENT.md`
- `01-TQ_Server.md`
- `docs/reports/audits/2026-08-27-AR-CODEBASE-AND-PLAN-ALIGNMENT-AUDIT.md`
- `docs/reports/audits/2026-08-27-AR-PRE-BUILD-REPAIR-REPORT.md`
- `docs/reports/audits/2026-08-27-AR-DONOR-CAPABILITY-TRANSFER-LEDGER.md`
- `docs/reports/runtime/2026-08-27-AR-PORTABLE-DISTRO-BUILD-STATUS.md`
- `docs/reports/harness/2026-08-27-TQ-ISOLATED-SIDE-WORK-DASHBOARD-INVENTORY.md`

Primary TQ documents:

- `README.md`
- `docs/README.md`
- `TQ_SERVER_INSPECTION_REPORT.md`
- `app_modules_inventory.md`
- `docs/managed_operations.md`
- `docs/native_orchestrator_worker_reviewer_loop.md`
- `docs/tq_self_development.md`
- `docs/harness_coding_and_learning_assessment.md`
- `docs/session_workspace_and_memory_graph_architecture.md`
- `docs/tq_reasoning_architecture.md`
- `docs/fleet_team_control.md`
- `docs/agent_profile_tool_and_skill_routing.md`
- `docs/typed_artifact_compiler_and_harness_roadmap.md`
- `docs/local_worker_model_qualification.md`
- `docs/adr/0001-tq-kernel-event-store.md`
- `docs/adr/0003-tq-kernel-leases-cancellation-approvals.md` through the
  relevant current kernel/runtime/coding ADR sequence, including ADRs 0018 and
  0020.

Primary TQ implementation evidence:

- `agent/managed_operations.py`
- `agent/agent_loop.py`
- `agent/bridge_agent.py`
- `agent/agent_compact.py`
- `agent/agent_orchestrator.py`
- `agent/sequence_slot_pool.py`
- `agent/agent_toolmaker.py`
- `agent/self_improvement_scheduler.py`
- `agent/agent_tot_branching.py`
- `agent/agent_prm.py`
- `agent/agent_prm_trainer.py`
- `shared/budget_ledger.py`
- `tq_kernel/`
- `tq_runtime/`
- `tq_coding/`
- `subject_adapters/tq_coding_workflow.py`
- `isolated_side_work/`

## Final finding

TQ gave AR a substantial head start: disciplined managed work, evidence,
verification, recovery, routing, tools, memory, evaluation, and enough scars to
show where real harnesses fail. Its next-generation strict runtime also points
toward the right authority model.

AR wins by consolidation and proof. It must turn TQ's many good parts into one
small authoritative spine, add the durable recursive agent graph and continual
harness strengths demonstrated by Prime Agent and Hermes, retain pi's compact
extensibility and release discipline, add a genuinely global resource-aware DAG
scheduler, and make self-building a guardian-controlled product transaction.

That is the harness required for the final unified Agent Rocko Linux distro.

## Calibration snapshot after review

Recorded in response to the user's 2026-08-27 request for a direct confidence
and completion rating.

### Understanding of the example harnesses

Current understanding rating: **9 out of 10**.

The comparison is now organized as an implementation ledger rather than one
undifferentiated feature list:

- Hermes Agent: cross-session memory, skill learning/refinement, delegation,
  messaging surfaces, schedules, remote/sandbox backends, MCP, voice, and
  trajectory/RL integration.
- pi: a small extensible core, unified provider API, strong TUI/SDK/extension
  surfaces, typed telemetry, session inspectability, and disciplined standalone
  release/supply-chain behavior.
- Prime Agent: persistent programmatic state, recursive durable agents, direct
  agent messaging, detach/reattach, passivation, goals, heartbeats, schedules,
  bounded autonomy, reversible continual-harness refinement, and headless
  JSON/RPC/ACP surfaces.
- OpenHands: composable agent SDK/server and reproducible isolated workspaces.
- Cline: shared agent core across surfaces, checkpoints, teams, worktree/DAG
  task boards, schedules, MCP, and headless operation.
- Aider: graph-ranked repository maps, precise Git change/undo behavior, and
  automatic lint/test repair loops.
- goose: portable desktop/CLI/API surfaces and broad MCP/ACP interoperability.
- OpenCode: compact plan/build separation, terminal experience, configuration,
  provider reach, and general subagents.
- Agent Zero: full Linux workspace/desktop, annotated browser, projects,
  profiles, plugins, MCP/A2A, and subordinate agents.
- Qwen Code: interactive, headless, IDE, SDK, composable stream, and shared
  daemon surfaces.
- Continue: repository-owned AI acceptance checks enforced in CI.
- Open Interpreter: a simple general computer/code-execution interaction model,
  with isolation weaknesses AR must improve.
- `eleurent/rl-agents`: reproducible planning, tree search, robust decisions,
  and budget-constrained policy research rather than an end-user harness to
  copy.

The remaining one point is deliberately withheld because the outside projects
will continue changing and AR has not yet run them through its common neutral
benchmark suite. Current official documentation establishes their feature
surfaces; benchmark execution must establish comparative quality and speed.

### How close TQ is to the intended AR harness

Overall architectural/product rating: **approximately 62 out of 100**.

| Dimension | TQ rating | Reason |
|---|---:|---|
| Breadth of useful harness ideas and features | **82/100** | Most important categories exist somewhere in TQ. |
| Proven live operational behavior | **74/100** | Managed operations, evidence, workers, review, routing, tools, recovery, and several real workflows are substantial. |
| Unified authoritative architecture | **52/100** | The legacy live harness and strict candidate remain separate, with overlapping state and lifecycle behavior. |
| Speed, concurrency, and resource control | **48/100** | Many local controls exist, but no global ready-frontier scheduler and multi-resource broker govern all work. |
| Context, memory, and long-task continuity | **65/100** | Strong durable pieces exist, but compaction and model-working projections remain fragmented. |
| Safe self-awareness and feature self-building | **32/100** | Self-development, toolmaker, skills, PRM, and LoRA are ingredients, not the complete guardian-protected product transaction. |
| Reproducibility and maintainability | **45/100** | Large monoliths, a very dirty tree, drifted documents, and two generations raise transfer and release risk. |

This means TQ is **closer in capability breadth than in final architecture**.
Roughly four-fifths of the important ideas have a recognizable TQ counterpart,
but only about three-fifths of the complete AR harness outcome is present when
unification, production proof, resource arbitration, self-building, security,
maintainability, and neutral benchmark superiority are included.

The missing portion is not mainly another pile of tools. It is the difficult
product work that makes all capabilities share one authority and remain fast,
correct, recoverable, resource-safe, and capable of safely building AR itself.

## ADR 0024 transfer checkpoint: canonical mediated tools

The first live TQ tool-runtime transfer is now complete under AR's own
authorities. This supersedes the earlier next-action calling for a catalog and
representative CPU/Codex operation.

Transferred and improved behavior includes:

- one explicit seal-once catalog instead of parallel registries or decorator
  discovery;
- closed bounded schemas, role-visible projection, default denial, provider-
  safe names, and unknown/out-of-catalog rejection;
- exact H1 role/skill/authority receipt validation, H2 live lease/fence/owner
  validation, and H3 operation/workload/attempt validation at dispatch;
- durable exact approvals for effects, prepared and terminal hash-chain events,
  immutable results, exactly-once replay, invocation collision detection, and
  fail-closed indeterminate recovery;
- finite durable provider turns, observed-turn reuse after approval, exact raw
  call-ID validation, and first-wins same-turn deduplication by resolved tool
  identity/version plus canonical finite arguments;
- effective transcript/count/approval/invocation/receipt/result paths use only
  the deduplicated tuple, while the raw provider observation remains immutable
  and replay deterministically derives the same tuple; separate turns are not
  deduplicated;
- strict native CLI response envelopes;
- headless/MCP catalog, pending-approval, status, receipt, and approval
  projections without another listener;
- comprehensive provider, tool, resource, process, and containment logs.

The live proof used `codex-cli 0.150.1`, two provider turns, and exactly one
bounded `repository.file_hash` call. It loaded no local model and used no GPU.
All provider/tool leases, process bindings, activities, cleanup requirements,
and contained processes reached zero.

The later donor-regression seam closes the duplicate-effect case not exercised
by that one-call live proof. Distinct provider call IDs carrying the same exact
tool and canonical arguments now execute once within that turn. Focused tests
cover raw-observation preservation, argument-key order, distinct arguments,
raw ID rejection, approval/restart/replay, and the deliberate across-turn
boundary.

This advances the estimates to TQ transfer **91%**, competitive behavior built
**68%**, neutrally proven superiority **0%**, and whole planned AR harness
**80% (8.0/10)**. The remaining gap is broader safe tool and product behavior,
not a reason to reintroduce TQ's parallel authority paths. See ADR 0024 and
`docs/reports/harness/2026-08-28-AR-MEDIATED-TOOLS-AND-CODEX-LIVE-REPORT.md`.

## ADR 0024 extension checkpoint: repository intelligence and H4 candidate

The next donor-behavior transfer is complete under AR's singular authorities.
This supersedes the file-hash-only checkpoint above.

Transferred and improved behavior now includes:

- bounded repository range reading and search with traversal, symlink,
  unstable-identity, UTF-8, directory/file/line/byte/result guards;
- separate read-worker and repository-self-build role/skill routing;
- explicit self-build status bound to the current H4 base, policy, lock, SBOM,
  gap, checks, and size limits;
- one exact-approval add/replace/delete candidate action routed through the
  existing content-addressed H4 assembler rather than a parallel editor;
- durable candidate receipt loading and immutable tree reverification;
- one canonical operation composition for the catalog, executor, provider
  runner, and headless approval authority;
- recursive plain-JSON projection of immutable results only at the provider
  boundary;
- exact process-observation reuse that removes a short-lived-child TOCTOU race
  without a retry maze.

Live `codex-cli 0.150.1` proof now covers search/range reading and a separate
four-turn, three-call self-build candidate operation. The write paused for
exact approval, resumed without replaying inference, sealed and reloaded one
candidate, left live source unchanged, and ended with zero leases/processes.
It did not qualify or promote the candidate. This boundary is intentional:
the proposing model never becomes its own reviewer or guardian.

The final source gate is 1,487 passed, 6 expected skips, and 399 subtests with
Ruff clean. Fresh independently relocated generation
`AgentRocko-0.1.0-20260828-092152` is promoted with SHA-256
`A23556EC463B478A2016974A1152809FC5CD057E01DFD0A607525F629BC53518`.

This advances estimates to TQ transfer **93%**, competitive behavior built
**71%**, neutrally proven superiority **0%**, whole planned AR harness
**82% (8.2/10)**, H4 **88%**, and H6/backend **83%**. The next material harness
gap is multi-file candidate planning plus independently executed model-authored
qualification and one guardian-controlled promotion journey. Command/browser/
creator breadth, installed whole-product replacement, compiled Windows
survival, recursive live journeys, semantic evidence, and neutral competitor
benchmarks remain. None is a reason to restore TQ's parallel registries,
schedulers, Python environments, ports, or lifecycle owners.

## Superseding transfer checkpoint: bounded plan through guardian promotion

The former multi-file live-promotion gap is now closed for one real CPU-only
journey under AR's singular authorities. This was a transfer of useful TQ
self-development behavior into AR's safer architecture, not another TQ runtime
or an appended donor distro.

AR now seals a complete multi-file plan behind one exact approval, independently
revalidates candidate and plan identities, compiles provider-selected reviewed
check IDs/dependencies into host-owned exact H2 executable/resource templates,
runs the acyclic graph, binds evaluation and review to the exact outcome, and
hands only an approved request to an independent guardian. The provider cannot
choose an executable or argv, receive a generic shell, review itself, or gain
promotion authority.

Live `codex-cli 0.150.1` proof completed four turns, three mediated calls, a
two-file candidate, two passing qualification checks, three passing promotion
health checks, durable objective resume, runtime stop, and zero final resource
or containment residue. The source gate is Ruff clean with 1,496 passed, 6
expected skips, and 399 subtests. Fresh direct-Python 3.14.7 portable generation
`AgentRocko-0.1.0-20260828-104735` independently relocated and is promoted with
SHA-256
`4B3E25E311A314F976BD586308EE875C3142B5854CC2CB7E578A944CC5CC5890`.

This advances estimates to TQ transfer **94%**, competitive behavior built
**74%**, neutrally proven superiority **0%**, whole planned AR harness **84%
(8.4/10)**, H4 **94%**, and H6/backend **85%**. The remaining transfer/product
gap is installed replacement, Windows survival/safe mode, safe everyday tool
breadth, broader recursive execution, semantic evidence, neutral benchmarks,
and complete donor product journeys. None justifies reviving TQ's parallel
registries, schedulers, Python environments, ports, or lifecycle owners.

## Direct-port continuation: bounded workspace manifest, 2026-08-31

One item of safe everyday TQ tool breadth is now closed without changing the
harness architecture. Donor `system_workspace_manifest` is adapted as
`repository.manifest` in AR's existing sealed mediated catalog, using only the
existing `repository.read`/`tool.invoke` authorities and
`repository.tool-inspect` skill. Counts, extensions, samples, largest-file
metadata, exclusions, coverage, and projection truncation are content-free,
stable, deterministic, and bounded. Hidden entries default off, while known
VCS/dependency/venv/cache/bytecode directories remain excluded.

The shared repository walker now rejects Windows reparse points, revalidates
containment and identity before opening queued targets, honors cancellation,
and caps all observed entries before sorting. Aggregate output budgets keep
both manifest and search below their 60-KiB executor contracts. This was a
direct behavior adaptation, not a donor dispatcher, index, daemon, service,
role, skill, route, dependency, process, Python/venv, GPU/model, UI, or
framework port. The full mediated-tool file passes 37 tests; targeted Ruff is
clean.

## Direct-port continuation: restricted coding search, 2026-08-31

TQ's proven `safe_regex_v1` behavior is now adapted into AR's existing
`repository.search` as version `1.1.0`. The useful behavior is the closed,
fixed-width matcher--not TQ's separate coding dispatcher, repository map,
index, parser, or source-capture plane. Literal remains the default mode.

Only literals, dots, character classes, and boundary anchors are accepted.
Every unsafe/malformed form is rejected before traversal; safe-regex lines are
limited to 64 KiB, elapsed regex work to nine seconds, and cancellation is
checked per line. Unicode casefold literal semantics and original preview
coordinates are both retained. Single-link-file enforcement also closes
hard-link content escape. The complete mediated-tool file passes 55 tests, two
exact catalog integration checks pass, and targeted Ruff is clean. No UI,
GPU/model, network, dependency, process, service, route, port, role, skill, or
framework was added.

## Direct-port continuation: bounded local-reference audit, 2026-08-31

TQ's useful `system_local_ref_audit` behavior is now adapted as
`repository.local_ref_audit` in AR's existing sealed mediated catalog. It uses
the same repository authority, inspection skill, stable walker, cancellation,
receipts, and content-addressed result artifact. No donor dispatcher, index,
repository map, service, role, skill, route, port, or framework was revived.

The honest scope is exact HTML `href`/`src`, CSS `url()`, and complete
unescaped static-string JavaScript `fetch`/`import` forms. Dynamic, escaped,
template, concatenated, and ambiguous syntax fails closed, and
`full_language_coverage` remains false. Entity/percent decoding plus
query/fragment removal happen before portable containment. Traversal,
absolute/drive paths, links/reparse points, multi-link files, unstable targets,
Windows ADS/device ambiguity, and every file/byte/reference/token/result bound
are enforced without returning source contents or absolute paths.

The complete mediated-tool file plus exact headless catalog gate passes 63
tests and targeted Ruff is clean. This added no UI, GPU/model, network,
dependency, install, process, service, Python, or venv.
