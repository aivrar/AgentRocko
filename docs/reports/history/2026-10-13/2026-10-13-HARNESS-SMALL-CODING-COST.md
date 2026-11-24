# Small coding request: correct autonomous result, efficiency target missed

C1098 asks a fresh normal owner to make the already-working recent-label helper handle long streams with memory bounded by the requested limit. It does not prescribe direct execution, a worker, a model, a task list or a workflow. Source remains C1096. This is a distinct requirement and small-request cost check, not a regression in C1097's original functional contract.

## Outcome

Rocko chose one Grok CLI worker and one independent Sol 6.1 low reviewer. The lead selected the workflow and assignments, with one repair round available. The worker made one permitted edit, replacing complete-history list storage/scans with an OrderedDict containing at most limit entries. Retained duplicates move to the end; new entries evict the oldest at capacity. Original validation, interface, docstring, canonicalization and one-pass behavior remain. Expected dictionary operation costs and label lengths still matter; this is not a measured general throughput benchmark.

All eleven frozen tests passed in the app's granted test run, including a 3,000-label allocation check with limit3 and a generous 256KiB peak bound. The previous implementation failed that new case at 1,707,534 bytes; it otherwise satisfied the old requirements. Only recent.py changed. The reviewer inspected the code, original and current-source matching test receipt, then approved. Final chat accurately reports the saved copy, file, behavior and evidence. No follow-up, repair or manual retry was used.

## Time, identity and decision limits

- Run requested at 71.810s after ten planning tool calls.
- Final answer at 353.855s (5m54s), beyond the nominal 300-second observer.
- 16 model calls and 29 tools: eleven Codex calls (260,623 input /3,128 output tokens), five Grok calls (114,468 input /8,075 output tokens).
- The observer exited at its limit. The first subsequent operation inspection already found both workloads completed; final collection found accepted/delivered. No active task was restarted and no product deadline was extended. This is a functional autonomy pass and an efficiency miss, not a within-window pass.
- Grok's recorded observed-model value is configured-default. This report does not pretend that value independently identifies a precise upstream model version.

The workspace-edit skill is assigned to the worker role, not the ordinary primary chat role. Therefore this run is not evidence of a permitted direct-edit fast path or proof that the lead ignored an available edit capability. Simple self-contained answers can remain direct; edits here still use the existing worker/reviewer boundary. No authority was widened to reduce cost. The lead did not select the available local model in this unconstrained request; local preference is not qualified by this run.

The saved screenshot was taken from a scrolled chat and still shows the earlier queued response. The final reply is verified in the transcript and completion receipt; this screenshot alone does not visually prove that reply was rendered. C1097 separately has the visible final-message check. No app restart or extra model run was performed for another screenshot.

## Evidence and cleanup

verify_acceptance.py checks only the saved evidence: exact current-source test linkage, unchanged protected files, one write, full reviewer reads, accepted/delivered status and the efficiency miss. The compact export preserves 11,469 earlier events in721 streams exactly, validates193 new events and57 artifacts. Tests were not rerun after they passed. No production code, routing policy, catalog or dependency changed.

This packet reuses C1097's visible browser and owned runtime, so UI journals/screenshots and final cleanup are sealed in that packet. Its manifest is linked by this checkpoint. The model, browser and source app were cleaned up, with zero live owned reservations and unchanged resource configuration. No build/install/credential change occurred.

Evidence: artifacts/maintenance/harness-direct-code-ux-20261013/. Next is saved-evidence cost analysis and a justified improvement only if it exposes a concrete problem; no unchanged repeat or claimed universal10/10.
