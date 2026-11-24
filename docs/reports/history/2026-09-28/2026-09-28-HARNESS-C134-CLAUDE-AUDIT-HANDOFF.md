# Harness C134: explicit copy identity for workflow assignments

2026-09-28. Source checks complete; live copy-ID handling and one scoped write observed. Full workflow failed on a separate test-argument mismatch. Cleanup verified and owned work stopped. Ready for bounded audit.

## Read first

- [Source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md) and [work ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json).
- [Harness intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md).
- [C134 plan](artifacts/maintenance/harness-workspace-assignment-context-20260928/PLAN.md), [source diff](artifacts/maintenance/harness-workspace-assignment-context-20260928/source.diff), [source identities](artifacts/maintenance/harness-workspace-assignment-context-20260928/source-identities.json).
- [C130 failed live attempt and C131 correction](artifacts/maintenance/harness-natural-workflow-20260928/RESULTS.md).
- [C132-C133 audit acceptance](artifacts/maintenance/harness-c129-c131-audit-acceptance-20260928/RESULTS.md), [Claude's audit](2026-09-28-CLAUDE-HARNESS-C129-C131-AUDIT.md), [previous handoff](2026-09-28-HARNESS-C129-C131-CLAUDE-AUDIT-HANDOFF.md).
- Broader research entry: [side_auditor/START_HERE.md](side_auditor/START_HERE.md) and [findings map](side_auditor/FINDINGS_MAP.md).

## Why this addition

C130's worker confused workflow/capsule IDs with the workspace-copy ID in prose,then spent its budget pursuing a nonexistent binding problem. C131/C133 corrected the error hint. This slice provides the existing binding directly as labeled host data: workspace_copy.experiment_id. It removes dependence on the owner writing the exact ID into an assignment. This is a small,provider-neutral context addition,not an authority change or general coding-competence claim.

## Five files to inspect

1. src/agent_rocko/workspace_session_bindings.py: share the same bounded ancestry resolver between workspace-root resolution and copy-context projection. Exact binding,release and receipt checks are unchanged. Return only experiment_id to prompt construction; no filesystem path,permission or global copy enumeration.
2. src/agent_rocko/orchestration_workflow_plan.py: optional host workspace_copy in the model's evidence payload. Exact one-field validation,existing ID validation and final byte bound. Prefix says identity is not a grant. Default None keeps legacy/unbound prompts unchanged. Plan hashes and saved-review evidence validation remain unchanged.
3. src/agent_rocko/orchestration_workflow.py: initial native/API context preview includes the same copy field before estimating route capacity. CLI-owned context retains its own admission boundary.
4. src/agent_rocko/orchestrator_fabric.py: actual workflow worker/reviewer dispatch resolves the assigned capsule's inherited copy. Ordinary chat/system contexts and legacy direct-operation prompts are unchanged. Saved review validation does not require a still-live copy.
5. tests/foundation/test_workspace_assignment_context.py: actual preview and worker/reviewer requests receive the ID,granted attempts stay bounded,missing/tampered/released copies fail and ordinary archived chat context remains available.

## Source verification

One new integration case failed before the change: workspace_copy absent from actual context preview.16 focused binding/release/new cases and41 adjacent plan/context/permission cases passed;57 distinct cases total. Ruff clean. All modified files preserve LF; root pyproject unchanged. Tests use isolated temporary workspaces and fixture providers. No full suite or successful-suite repetition.

## Live comparison design

Identical driver and less-prescribed owner prompt to C130,with a new state/evidence tag natural134. Sol medium owner,Qwen3.8-27B16K/4K worker,Astra medium reviewer; existing available capsules/user grant supplied. Workflow360s,observation480s,12local-call bound,one repair round. This controlled rerun is justified by a new production context mechanism,not merely to turn old evidence green. No manual rescue or silent retry.

Acceptance requires actual contained tests,independent saved-code/test/change review,automatic owner completion,exact tested-source identity,only granted changes,and model/process/credential/resource cleanup. The reviewer may use saved changes to verify preserved interfaces; a particular baseline-file tool call is recorded but not mandatory. No prescribed tool order. Claims stay limited to this task and these supplied roles.

## Rules and remaining boundaries

Harness only; assistant repairs it directly. Small complete changes,necessary focused tests,no speculative refactors/provider matrix. Do not rerun historical one-shot drivers. Do not repeat passed checks without new evidence. Preserve source hashes and original line endings; dirty Git is not a clean baseline. No app build/install/activation or downloads in this slice. Keep installed guardian stopped until its C129/C132 source fixes are qualified and delivered. Leave user LM Studio and unrelated Omni WSL alone. Size/portability work remains deferred. Broader B09/B10,startup timeout and installed acceptance remain open.

## Final live outcome and resume

[Results](artifacts/maintenance/harness-workspace-assignment-context-20260928/RESULTS.md), [verified observation/cleanup](artifacts/maintenance/harness-workspace-assignment-context-20260928/natural134/observation-verification.json).

The labeled ID appears in every local request. Qwen correctly read the assigned copy and saved one stats.py repair; all other copy/canonical files unchanged.3local calls,49.213s inference,max estimated context11631/16384. Owner0status polls. This is useful progress beyond C130,not a full success or a controlled general speedup claim.

The owner rendered the authorized test command as prose and Qwen sent runtime=python with arguments=[python,script,-v]. The grant allows [script,-v],so MediatedToolPermissionDenied stopped the workload before any test attempt/command. Independent review was not reached. No manual rescue or retry. The observer's cleanup cancelled failure-completion delivery; no production delivery failure is claimed. Total from load completion through cleanup231.495s.

Next scope:preserve exact runtime/arguments/timeout from the canonical task grant in delegated context,and determine whether correctable command-shape errors can provide feedback without weakening authorization. Account for smaller contexts,revocation/expiry and inherited-copy/role checks. Do not silently remove executable arguments or broaden command equality. This is recorded under B09-03,not implemented here.

Exact model unload,zero resource/activity/process counts,credential removal and canonical/copy identities independently verified. AR WSL terminated after work; user LM Studio and unrelated Omni WSL unchanged. Native C129/C132 fixes remain uninstalled. Source ledger C134 and scorecard updated. Do not replay historical scripts or repeat passed suites without a new reason.
