# Finish ordinary application self-update and restart

2026-10-18. Completed bounded slice, following the user's questions about the two portable executables. The original plan below is retained to show its scope.

The real installed source update, automatic guardian restart, exact revision check, original-conversation continuation and deliberate failed-start rollback all passed. The visible change was independently reviewed by Grok; candidate preparation needed operator correction of its regression test. This proves the integrated update journey, not unassisted model authorship. See [proof and self-audit](../../artifacts/maintenance/self-update-restart-20261018/RESULT.md), receipt C1241. No full Linux image was rebuilt or model transferred.

## Operator source edits (C1243)

The normal developer workflow is **edit supported Python/UI source beside the EXE, close AR, then reopen `AgentRocko.exe`**. Startup prepares and applies those changes automatically through the existing stopped-app transaction. There is no manual staging, hash copying or Apply step for those edits. Failed-start rollback retains the prior working application; unchanged failed source is not retried indefinitely.

This synchronizes `src`, contracts and the two existing editable product JSON files. It keeps the installed native host, bootstrap, optional-component manifests, models, libraries and user data in place. A change to Python/dependency requirements still needs its runtime/component build; changing a wheel's source-asset patterns alone does not. Installations without a colocated source checkout behave as before.

Rocko's own reviewed candidate promotion remains separate: it still requires the existing checks and authorization. An unchanged operator checkout does not revert a separately accepted candidate. This startup path is for the operator's trusted checkout, not a new model permission.

## Reviewed agent updates (C1241)

One understandable operation: **Apply changes and restart**. Rocko can request it after its self-edit has passed the existing checks and authorization. A user can use the same operation for a prepared development update. Show progress, restart through the existing guardian, then return to the saved conversation/task with the actual result.

Ordinary supported Python/UI changes use the small source updater. Model files, user data and installed libraries stay in place. Dependency/bootstrap/native changes report that their existing build path is required. Startup consumes an exact staged update, not an arbitrary dirty working tree.

## Confirmed components and gap

- `docs/decisions/0025-native-windows-guardian-and-installed-product-replacement.md`: the external `AgentRocko.exe` exists to supervise replaceable `AgentRockoRuntime.exe`, installation/restart/recovery and exact runtime health. Reuse that separation.
- `packaging/windows/update_application_source.ps1` and `packaging/linux/update_application_source.py`: stopped-app prepare/apply/recover source-update path, with exact hashes, installed-baseline checks and retained originals. It avoids full image export and model transfer for supported source changes.
- `src/agent_rocko/production_self_build.py`, `promotion_readiness` / `promotion_handoff`: the production candidate path still reports `ready_for_installed_promotion: False` and a complete portable-envelope build boundary. It does not connect a qualified ordinary application candidate to the newer small source updater.
- `src/agent_rocko/ui/governance-workspaces.js`: the current UI accurately says the handoff does not promote, restart or mutate the installed app.

The missing integration is qualified candidate -> outside-process source update -> guardian restart -> verified outcome and conversation/task continuation. A helper passing its own tests does not establish this whole journey.

## Implementation order

1. Reconcile exact candidate/check/reviewer identities with the installed baseline and source-updater change-class rules. Reuse existing checks; reject stale or changed bytes. Preserve the existing full-runtime route for changes outside the source-update class.
2. Connect the handoff to a narrowly owned host operation that outlives the app. Before shutdown, durably save the exact update and continuation checkpoint. Wait for a safe maintenance boundary; do not interrupt unrelated work silently. Reuse the guardian and updater rather than creating another broad process supervisor.
3. Apply supported changes while stopped, restart using the normal guardian path, and check both runtime health and the exact installed application revision. Bind rollback to retained exact prior bytes. Existing Recover handles pending source updates; verify a separate complete-update/failed-health rollback rather than assuming Recover covers that case.
4. Resume the saved conversation/task and report updated, rolled back, blocked or interrupted accurately. Add the same simple UI action and status surface for the user. Rocko invokes that operation through its existing permission/authorization flow; avoid a second maintenance-command workflow.
5. Qualify one small visible Python/UI change through the complete chain, one injected failed-start/health rollback, and checkpoint recovery at the actual host/app boundary. Use focused existing tests and necessary regression cases. Do not rerun model/engine benchmarks or build the full distro merely to prove an ordinary source update.

## Completion standard

- User/agent can initiate the operation without PowerShell commands or hand-copied bundle IDs/hashes.
- A real UI change survives an automatic restart and its installed revision is verified.
- The originating task resumes with a truthful durable result.
- Failed update/health recovers the prior working application and preserves the task.
- Unsupported change classes produce a clear build-required result before mutation.
- Models, settings, credentials and user media remain intact; resources owned by the stopped run are reconciled.

These gates passed together for the bounded ordinary-source change. Dependency/bootstrap/native changes still require their build path; existing sessions need an explicit routing update to gain the new model tool. No third executable was added. The failed-start test waited the existing configured five-minute health deadline before automatic rollback.
