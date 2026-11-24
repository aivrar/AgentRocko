# Agent Rocko TQ required-tool source preservation

Date: 2026-08-30

This is a preservation and provenance tranche, not a production tool port.
It closes the risk that profile/skill-required TQ behavior could disappear
because its registrations live outside TQ's `tools/` tree.

## Exact scope

The 21 required tool IDs are:

- `check_task_status`
- `conversation_control_overview`
- `create_task_plan`
- `delegate_tasks`
- `fleet_list_presets`
- `fleet_load_preset`
- `fleet_select_preset`
- `fleet_status`
- `fleet_team_apply`
- `fleet_team_catalog`
- `fleet_team_plan`
- `fleet_team_release`
- `fleet_team_status`
- `managed_operation_git_publish`
- `reasoning_allocation_preview`
- `run_skill`
- `search_skills`
- `spawn_subtask`
- `workspace_branch`
- `workspace_checkpoint_compare`
- `workspace_promotion_review`

The donor contains 29 real execution registrations for these 21 IDs because
some behavior is deliberately published through more than one surface:

- 15 `register_tool` agent-registry registrations;
- 7 request-scoped `registry.register` orchestrator registrations;
- 7 conditionally enabled `server.tool` native-MCP registrations.

`fleet_status` has all three surfaces. `delegate_tasks` and the five fleet-team
tools each have orchestrator/native-MCP or agent-registry/native-MCP surfaces.
The remaining tools each have one real registration.

`shared/tool_humanization.py` also mentions `create_task_plan`, but that call
only registers display wording. It is explicitly classified as
`display_humanization_only`, is excluded from the source payload, and is not
counted as executable provenance. Profile, skill, documentation, and test
mentions are likewise requirements/evidence rather than execution
registrations.

## Preserved implementation evidence

Thirty-one explicitly traced files were copied byte-for-byte under:

`config/product/harness-library/tq-required-tool-source/`

This is not a donor-tree copy. The selected files are the eight registration
owners plus their directly traced behavior/authority modules for task plans,
worker pools, reasoning allocation, managed Git publication, durable managed
operations, native delegation, conversation control/history, workspace
checkpoint/promotion, fleet control, skill execution/search, artifact storage,
and shared route/capability support.

Exact payload identity:

- files: 31
- bytes: 3,401,068
- aggregate SHA-256:
  `6db6e07fd3e438f52be7ce7f3cce37266ab72a3071bbf03883ad505351f8b6ae`
- donor Git HEAD at transfer:
  `8f52e1bf60df56b686759e447b230ff069a13481`
- donor tree state: dirty/untracked review required

Every file's byte count and SHA-256, every expected tool ID and registration
count, direct per-tool implementation paths, and the humanization-only
exclusion are recorded in:

`config/product/harness-library/required-tool-source-manifest.json`

## Static inventory boundary

`src/agent_rocko/harness_required_tool_source_library.py` verifies the exact
manifest and source payload, rejects symlinks/special/unmanifested files,
enforces per-file/whole-payload bounds, and parses only the eight declared
registration sources with Python's AST.

It recognizes only the three proved execution-registration shapes above. It
does not scan arbitrary mentions, import donor modules, execute top-level donor
code, add the payload to Python's import path, or register any tool. Every
returned record is fixed to:

- `adaptation_state=preserved_pending_adaptation`
- `source_preserved=true`
- `production_registry_enabled=false`
- `execution_enabled=false`

This distinction is mandatory:

1. source-preserved means the behavior cannot be silently lost;
2. AR-adapted means an AR-owned authority and policy implement it;
3. production-enabled means that adaptation has passed lifecycle, security,
   dependency, shutdown, and behavior qualification.

Only state 1 is claimed here.

## Verification

The preservation/library tests prove exact aggregate identity, all 21 tool
IDs, all 29 execution registrations, the three registration surfaces, direct
implementation provenance for representative sophisticated behaviors,
humanization exclusion, non-import/non-execution, drift rejection,
unmanifested-file rejection, and refusal of implicit execution qualification.

Focused result with adjacent retained behavior/tool-source libraries:

```text
17 passed in 9.03s
```

Ruff passed for the new inventory module and tests. No UI, model/GPU work,
downloads, public ports, CLI/catalog wiring, or production tool activation was
performed.
