# Agent Rocko production specialist read-plane and inference routing closure

Date: 2026-08-31

## Outcome

Agent Rocko now has explicit production routing profiles for repository/coding
and security review, independent specialist review, memory/context/history,
browser/current-web-session observation, TTS, Omni/Comfy, VME/shared media,
and creator orchestration. The policy is `agent-rocko.default@2.0.0` with 16
roles, 19 skills, and 13 production phases.

The unified application-service registry remains the sole implementation
boundary. Thirty-four specialist projections call it in process and expose
only handler-audited observations. They do not make donor code executable,
add a generic `run_skill`, add a listener, start a process, reserve resources,
or enable recursive effect approval. Every effect remains master/API-owned.

Machine-readable phase truth is in
`config/product/harness-library/recursive-phase-dispositions.json`. Exact
projection truth is returned by
`agent_rocko.mediated_application_services.specialist_read_projection_inventory()`.

## Production specialist routes

| Family | Phase | Role profile | Selected skill |
|---|---|---|---|
| repository/coding/security | `operation.repository-specialist.worker` | `worker.repository-tool` | `repository.security-observe`, `repository.tool-inspect` |
| independent specialist review | `operation.specialist-review.reviewer` | `reviewer.independent` | `evidence.review`, `review.security-observe` |
| memory/context/history | `operation.context-history.worker` | `worker.context-observer` | `context.history-observe` |
| browser/web-state observation | `operation.browser-control.worker` | `worker.browser-control` | `browser.control` |
| TTS observation/planning | `operation.tts-observation.worker` | `worker.tts-observer` | `tts.observe` |
| Omni/Comfy observation/planning | `operation.omni-comfy-observation.worker` | `worker.omni-comfy-observer` | `omni-comfy.observe` |
| VME/shared-media observation/planning | `operation.vme-media-observation.worker` | `worker.vme-media-observer` | `vme-media.observe` |
| creator orchestration observation | `operation.creator-orchestration.worker` | `worker.creator-orchestrator` | `creator.orchestration-observe` |

The prior chat, generic application-service, repository-analysis,
repository-tool, and independent review phases remain present. Dormant effect
skills remain disabled and have no production phase.

## Audited application-service observations

The specialist table is intentionally narrower than each public capability.
Actionless capabilities below are already read-only contracts; action-based
capabilities are filtered before their handler runs.

| Family | Capability | Allowed specialist actions |
|---|---|---|
| repository/review | `implementation.read` | all current reads except `refresh`: `capabilities`, `capability`, `describe`, donor behavior/tool/source/disposition pages, `qualified_skills`, `search`, `self_model`, `status` |
| repository/review/context | `logs.read` | complete bounded read contract; no action selector |
| repository/review/context/creator | `operations.read` | complete owner-normalized read contract; no action selector |
| repository/review/context/creator | `harness.operations` | `capabilities`, `events`, `status` |
| context | `history.read` | `capabilities`, `recall`, `search`, `status`; `refresh` excluded |
| context/creator | `orchestrators.read` | `capabilities`, `capsule`, `inbox`, `operation`, `overview`, `routing`, `snapshot`, `transcript`, still permission-scoped |
| browser | `browser.control` | `session.list`, `status` |
| TTS | `tts.manage` | catalogs, environment/readiness, projects/jobs, voice/model metadata, diagnostics, worker observations |
| TTS | `tts.synthesize` | `dry_run` only |
| Omni | `omni.manage` | `analyze`, catalogs/engines/placement, runtime and worker observations |
| Omni | `omni.generate` | `schema`, `status`, `dry_run`, `operation` |
| Comfy | `comfy.manage` | `discover`, `instances`, model/node search, `supervisor_status` |
| Comfy | `comfy.workflows` | `analyze`, `compile`, catalog reads/materialization, catalog/runtime events |
| VME | `vme.projects` | `capabilities`, `list`, `load`, `production_preview` |
| VME | `vme.timeline` | `capabilities`, `events`, `preview`, `render_contract`, `render_preflight` |
| VME | `vme.render` | `capabilities`, `analyze`, `operation`, `events` |
| VME | `vme.audio` | `capabilities`, `styles`, `dry_run`, `operation` |
| VME | `vme.beats` | `capabilities`, `dry_run`, `operation`, `events` |
| shared media | `media.audio` | `capabilities`, `peaks`, `dry_run`, `operation` |
| shared media | `media.finish` | `capabilities`, `analyze`, `status`, `events` |
| creator orchestration | `orchestrators.plan` | `capabilities`, `allocation_preview` |
| creator orchestration | `models.fleet` | its established read set, including selection/load planning and team catalog/plan/status |
| creator orchestration | `observability.read`, `resources.read` | complete bounded read contracts; no action selector |

There are separate projection tool IDs where two specialist skills read the
same capability. This preserves least authority: selecting one specialist
skill never makes another specialist's tool visible.

## Effect exclusions

The following remain outside every specialist projection:

- browser navigation, interaction, snapshot/screenshot capture, and session
  lifecycle;
- all outbound web research because network disclosure requires exact
  approval;
- TTS synthesis, transcription, imports/deletes, model load/unload/scale,
  cancellation/recovery, and `tts.synthesize.status` because that status path
  can reconcile durable resource state;
- Omni/Comfy model and worker lifecycle, generation/submission,
  cancellation/recovery, workflow catalog mutation, `comfy.manage.start` even
  though one payload mode is called dry-run, and `comfy.workflows.status`
  because `refresh=true` can reconcile/persist state;
- VME transcription, ingestion/edit/application, generation, render submit,
  recovery, cancellation, and deletion;
- creator creation/delegation, model loading, resource reservation, and all
  operation lifecycle effects.

This avoids an action-name shortcut: a public action was admitted only after
its concrete handler path was checked. In particular, no tool projection can
smuggle an effect by changing a `dry_run` flag.

## Deterministic inference-team binding

Every planned inference-team role now carries a hash-bound `harness_routing`
record with policy ID/version/hash, production phase, workload role, concrete
role-profile ID/version, and exact selected skill IDs.

Mapping is deterministic:

- orchestrator, planner, worker, and auxiliary roles use creator-orchestration
  observation;
- coder roles use the repository specialist;
- researcher roles use context/history observation;
- reviewer and verification roles use the independent specialist reviewer;
- browser roles use browser observation;
- media roles are selected by exactly one declared capability domain: TTS,
  Omni/Comfy, or VME/shared media. Cross-domain ambiguity fails closed.

The adoption authority recomputes and validates the binding before applying a
reviewed plan. Adoption status carries the same binding for workload builders.
Capsule identity semantics did not change: capsule IDs are still derived only
from adoption ID, logical role ID, and seat. Routing metadata is not written
into the durable agent-graph capsule identity or drift fields.

## Explicit migration boundaries

This tranche does not silently weaken either restart fence.

1. `ModelHarnessRuntime._ensure_session` compares the complete persisted
   `routing.policy.bound` event with the active policy. A session bound to a
   pre-2.0 policy is therefore rejected until an explicit session migration or
   replacement is performed. No automatic migration was added here.
2. Newly generated inference-team plans use plan algorithm 1.1.0. A legacy
   reviewed/adopted plan without `harness_routing` cannot pass the new adoption
   validator and must be explicitly replanned. No inference-team adoption
   state was present under the repository `state` tree during this change.

## Clean seam for later active-published-skill routing

Publication authority was not changed. The clean non-overlapping follow-on
seam is the existing immutable routing chain:

1. resolve one exact active, qualified published skill ID/version/hash;
2. construct or select an explicit versioned `HarnessSkill` and
   `HarnessPhaseRoute` whose required authorities fit one role-profile ceiling;
3. bind it through `HarnessRoutingPolicy.bind`;
4. let `MediatedToolRegistry.manifest(binding)` expose only tools whose exact
   required skill IDs and authorities match;
5. retain `OrchestratorFabric._recursive_tool_manifest` as the final fail-closed
   check for missing backends and any approval-bearing tool.

That future work should add an explicit published-skill phase/binding, not a
generic `run_skill`, and should keep publication/promotion effects on their
existing authority. The current specialist projection inventory gives the
read-tool side of that seam without coupling it to publication state.

## Qualification

- 27 routing/projection tests passed.
- 20 inference-team planning/adoption and fleet-contract tests passed.
- Two focused model-harness routing/restart-fence tests passed.
- The focused self-model composition check passed as part of a 48-test run.
- Ruff passed over every changed Python and test path.
- Both changed JSON contracts/ledgers parsed successfully.
- No UI, rootfs, MCP/ACP entrypoint, donor creative source, GPU/model, service,
  listener, or publication-authority work was performed.

## Follow-on routing migration closure

Immediately after this specialist tranche, the separately owned migration
boundary named above was implemented. Pre-2.0 sessions remain fail-closed and
are never migrated at startup. An authorized caller can now inspect one exact
capsule through `orchestrators.read?action=routing`, then explicitly advance
an idle session through `orchestrators.manage?action=routing_rebind` using the
exact prior policy hash, observation timestamp, and command ID.

The runtime holds the cross-process session execution lease, rejects system-
policy drift and every active, paused, or receipt-indeterminate attempt, and
appends immutable `routing.policy.rebound` plus `routing.policy.bound` events.
It preserves all prior history and provides deterministic replay/conflict
semantics. The new read-only `routing` observation is included in both context
and creator specialist projections; it adds no effect authority.
