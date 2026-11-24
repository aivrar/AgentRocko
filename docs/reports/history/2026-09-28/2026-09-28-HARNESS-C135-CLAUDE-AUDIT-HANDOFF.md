# Harness C135: exact delegated command context

**C136 update:** [Claude independently audited C134 and C135](2026-09-28-CLAUDE-HARNESS-C134-C135-AUDIT.md), found no defects and changed no code. [Audit accepted and fingerprints verified](artifacts/maintenance/harness-c134-c135-audit-acceptance-20260928/RESULTS.md); no tests or models rerun. The separate invalid/existing-agent reservation-before-validation issue is confirmed as the next fix. The C135 live command path is still unqualified. The original checkpoint below is retained as history; independent source audit is now complete.

2026-09-28. Good bounded source-audit checkpoint.49 targeted cases pass. The one live comparison failed during owner agent creation, before worker context was used. All owned work is stopped and cleanup verified. No app build/install/activation/download.

## Read first

- [Source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md); [work ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json); [harness intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md).
- [C135 results and next issue](artifacts/maintenance/harness-workspace-command-context-20260928/RESULTS.md); [source review](artifacts/maintenance/harness-workspace-command-context-20260928/SOURCE-REVIEW.md); [plan](artifacts/maintenance/harness-workspace-command-context-20260928/PLAN.md).
- [Exact diff](artifacts/maintenance/harness-workspace-command-context-20260928/source.diff); [source hashes](artifacts/maintenance/harness-workspace-command-context-20260928/source-identities.json); originals in that directory's originals/ tree.
- [C134 handoff](2026-09-28-HARNESS-C134-CLAUDE-AUDIT-HANDOFF.md) and [C134 results](artifacts/maintenance/harness-workspace-assignment-context-20260928/RESULTS.md). C134 supplied the copy ID; its local worker wrote correct code but submitted runtime=python with an extra python in argv. Independent C134/C135 audit is not yet claimed.
- Broader research: [side_auditor/START_HERE.md](side_auditor/START_HERE.md) and [FINDINGS_MAP.md](side_auditor/FINDINGS_MAP.md).

## Changes to audit

1. src/agent_rocko/task_workspace_authorization.py: new read-only assignment_context resolves the exact canonical user event and its recorded grant. Checks event ordering, prompt hash and caller copy; projects canonical options with active/revoked/expired state. No grant mutation, approval, attempt reservation, renewal or command rewriting.
2. src/agent_rocko/orchestration_workflow_plan.py: optional workspace_task in evidence_prompt, matching original request and workspace_copy required. Strict validated options/state and final byte bound. Instructions preserve exact runtime/arguments/timeout, remind that runtime selects the interpreter, and retain reviewer/read-only and effect checks.
3. src/agent_rocko/orchestration_workflow.py: include the same grant projection in initial native/API request capacity admission. CLI-owned context keeps its admission boundary.
4. src/agent_rocko/orchestrator_fabric.py: include projection at actual workflow worker/reviewer dispatch. Direct legacy operations unchanged. Saved-review validation still omits optional dynamic context; no live grant needed for historical interpretation. System contexts, routing fingerprints, plan hashes and completed replay unchanged.
5. tests/foundation/test_workspace_assignment_context.py: real preview and fake-provider worker/reviewer request assertions plus expired/revoked, wrong-copy, canonical-event/prompt mismatch and ungranted cases.

No API/schema/catalog changes. Existing exact permission checks remain untouched, including at effect admission. A snapshot can become stale while inference runs; this is expected and does not bypass live checks. Shared limits in options are totals, not a new allowance for each worker.

## Tests and live evidence

49 distinct targeted passes; one before-fix missing-context regression. Combined run48pass/1test setup error; corrected genuine changed-event fixture then1pass. Ruff clean; LF and root pyproject preserved. Test logs are in the C135 artifact directory. No full suite, repeated passed suites, UI changes or screenshots needed for this non-UI slice.

[Live verification](artifacts/maintenance/harness-workspace-command-context-20260928/natural135/observation-verification.json) checks the ACTUAL failure. Driver/prompt identical to C134 with fresh isolated state /tmp/ar-repository-natural135. Owner Sol medium, local Qwen3.8-27B16K/4K, reviewer Astra medium; existing agents supplied, owner chooses tools/workflow. Owner instead recreated local-worker with invalid conversation settings. Host reserved its ID before validation; corrected attempts then failed on reservation fingerprint. No workflow, Qwen inference, write, test or review. No rescue or repeat run. Do not call this a Qwen failure or live qualification of C135.

Independent cleanup verified unchanged canonical/copy fixtures,0resources/activities/processes, credential removed and exact model unloaded.174.996s load-complete to cleanup. AR WSL stopped; unrelated Omni WSL/user LM Studio unchanged. Installed guardian remained stopped.

## Next bounded work

Fix invalid agent-creation admission before durable continuation reservation, including existing-agent collision behavior. Evidence: orchestrator_application_services.py around791 invokes reserve_capsule before later create/conversation validation; workflow_delivery_journal.py around190 permanently binds capsule ID to full-payload hash. Saved events show the invalid first request wrote the reservation, then corrected requests conflicted. Preserve exact retry identity, concurrent admission and uncertain-side-effect safety; never relax fingerprint equality merely to make retries pass. Improve owner reuse/discovery only if materially required by the observed case. After a justified source fix, one bounded integrated comparison can cover it and the still-unqualified C135 live command path. Avoid blindly repeating provider trials.

Broader B09/B10, historical startup timeout, native guardian delivery and installed acceptance remain open. App size/portability deferred outside harness scope. The comparison scorecard rating is not application-readiness proof.

## Persistent user rules

Assistant repairs harness directly; AR does not build its own harness. Speed is King, Quality is God. Small complete robust changes, no speculative refactors, no extra scope or unnecessary model matrix. Relevant targeted tests only; do not repeat successful checks without changed behavior or new evidence. Do not build/package/install/activate the app without authorization; fast source work is authorized, and prior guardian test compilation permission is not a request for packaging. Installed guardian must stay stopped until C129/C132 fixes are qualified and delivered. Do not replay old activation/build drivers or edit guardian-state. No new downloads/runtimes. Grok near quota; avoid unnecessary use/spend. Keep project portable; preserve exact source line endings and unrelated edits. Dirty Git is not the baseline: use saved originals and receipt hashes. Update the canonical ledger for every material new finding; hand off failures honestly. Never replay historical one-shot evidence scripts. Stop after sufficient verification.
