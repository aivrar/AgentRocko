# Agent Rocko post-specialist integration closure

Date: 2026-08-31  
Scope: Specialist routing policy 2.0.0 integration with published skills,
harness bootstrap, inference-team planning/adoption, ACP/MCP composition, and
explicit persisted-session routing-policy status/rebind.

## Outcome

The bounded post-specialist integration audit is complete. Two concrete
compatibility defects were found and repaired. The resulting composition keeps
specialist tools read-only, keeps effect ownership at the master orchestrator
and canonical application-service/API boundaries, and does not introduce a
generic `run_skill` surface.

ACP continues to construct the environment-composed model harness, so it uses
the same active first-party plus reviewed published-skill routing policy as the
normal harness bootstrap. MCP remains an intentionally read-only projection of
canonical state with `harness=None`; it neither gains model execution nor a
second effect authority.

## Defect 1: persisted inference-team adoption after a policy upgrade

### Problem

Persisted inference-team records were revalidated by requiring every stored
`harness_routing` receipt to equal the currently installed default policy. A
routing-policy upgrade could therefore make an already-active adoption record
unloadable. That blocked status inspection and, more seriously, could prevent
release of capsules and teams that AR already owned. Team planning also derived
its routing receipt from the base default policy instead of the actual
published-skill-composed runtime policy.

### Repair and invariants

- New plan application still requires an exact receipt for the active routing
  policy; policy drift is never accepted for a new effect.
- The team planner and adoption authority receive the actual composed runtime
  policy. Composition fails closed if their policies differ.
- A persisted historical routing receipt is structurally and canonically
  validated, remains part of the plan hash, and is not silently rewritten to
  the current policy.
- Status compares the historical receipt with the current policy and reports
  explicit per-capsule and aggregate `harness_routing` drift.
- Historical policy drift does not strand owned resources: release remains
  available and removes only the adoption's owned capsules/team.

## Defect 2: routing-policy rebind ignored operation streams

### Problem

The explicit persisted-session rebind checked only the session stream.
Repository worker/reviewer attempts and recursive model attempts are durable in
operation streams. A session could therefore appear idle while related work was
active, paused, or receipt-indeterminate, allowing a policy boundary to move
across unfinished work.

### Concurrency, time, blocker, and replay invariants

1. A new rebind holds the exact session execution lease before inspecting or
   changing the session policy.
2. Operation streams are discovered by exact canonical session identity and
   `stream_kind="operation"`, using bounded deterministic keyset pages. Streams
   from another session cannot enter the result.
3. Operation stream IDs are sorted deterministically and their execution leases
   are acquired in ascending order. Any unavailable lease fails closed and
   identifies the exact operation stream.
4. After all discovered operation leases are held, the exact-session stream set
   is enumerated again. Any set change aborts the rebind rather than accepting a
   partial view.
5. `observed_at_ns` must not predate either the session stream head or any
   operation stream head.
6. Rebind blockers cover unfinished ordinary chat/inference attempts,
   repository worker/reviewer attempts, recursive model attempts, and paused
   operation lifecycle. Each blocker identifies `stream_id`, `stream_kind`,
   nullable `operation_id`, attempt kind, correlation identity, and state.
7. Operation leases are released in reverse acquisition order in `finally`; the
   session lease is released last. Partial acquisition and all failure paths
   therefore release every lease already obtained.
8. Exact replay of a previously completed rebind is resolved before operation
   lease acquisition. A later operation may be active without preventing return
   of the original immutable receipt. Reuse of the command ID with changed input
   conflicts.
9. New repository and borrowed recursive-model starts briefly hold the session
   lease while validating the bound policy and durably creating the operation
   attempt. This closes the stream-creation race with rebind.
10. `routing.policy.rebound` stores the compact migration receipt only. The full
    current policy is stored once in the following `routing.policy.bound`
    event. Existing monotonic observation enforcement is preserved.

## Changed paths

Production code:

- `src/agent_rocko/harness_event_store.py`
- `src/agent_rocko/model_harness_runtime.py`
- `src/agent_rocko/harness_routing.py`
- `src/agent_rocko/inference_team_specs.py`
- `src/agent_rocko/inference_team_adoption.py`
- `src/agent_rocko/component_application_services.py`
- `src/agent_rocko/cli.py`

Regression coverage:

- `tests/foundation/test_harness_event_store.py`
- `tests/foundation/test_model_harness_runtime.py`
- `tests/foundation/test_inference_team_specs.py`
- `tests/foundation/test_inference_team_adoption.py`
- `tests/foundation/test_published_skill_routing.py`

## Verification evidence

- Full `tests/foundation/test_model_harness_runtime.py`: 33 passed in 7.83
  seconds.
- Combined event-store, routing, published-skill, inference-team,
  component-service, bootstrap, and protocol foundation gate: 76 passed and 1
  skipped in 26.96 seconds.
- Orchestrator integration and specialist-projection gate: 13 passed. Its
  187.47-second duration came from the existing repeated source-graph fixture;
  it did not start an external provider, model, or service.
- Final selected regression/composition gate: 8 passed in 3.38 seconds:
  - `test_stream_directory_filters_one_exact_session`
  - `test_policy_rebind_fences_exact_session_operation_stream_attempts`
  - `test_policy_rebind_releases_sorted_operation_leases_after_contention`
  - `test_team_plan_binds_the_composed_runtime_policy`
  - `test_policy_upgrade_reports_routing_drift_but_preserves_owned_release`
  - `test_active_prompt_only_publication_adds_one_explicit_rollback_aware_phase`
  - `test_acp_v1_session_prompt_stream_and_durable_load_use_canonical_runtime`
  - `test_mcp_stdio_composes_read_only_canonical_fabric`
- Ruff passed on every changed production and regression-test path.

These gates overlap and must not be added together as a unique-test total.

## Honest non-actions and limits

- No UI implementation or UI handoff file was changed. The mandatory pre-UI
  conversation remains in force.
- No creative-donor lifecycle, immutable-rootfs lifecycle, or full behavioral
  disposition ledger was changed.
- No model was loaded or downloaded; no GPU test, live provider inference,
  service, listener, rootfs build, browser automation, network operation, or
  external process was started.
- No broad full-project suite was run. Verification was deliberately limited to
  the affected foundation and integration surfaces.
- No automatic persisted-session migration was added. An ACP or other existing
  session with an older policy continues to require the explicit authorized
  routing-rebind action.
- No specialist effect authority, generic skill executor, bulk activation of
  preserved donor skills, or claim of whole-donor/UI readiness was added.

