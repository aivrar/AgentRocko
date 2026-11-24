# C1054: settled workflow scan cost

Measured and reduced one redundant read path in background scheduling. Accepted workflows no longer call the nested-cleanup helper that reread the journal merely to return false for accepted state. Completion still revalidates the workflow, native operation, child and resource evidence. No eligibility result is cached between passes. Blocked/cancelled cleanup, repetition and active/scheduled work retain their paths.

Evidence: `artifacts/maintenance/harness-terminal-scan-cost-20261013/`.

An isolated fixture creates three accepted workflows using synthetic providers. Two complete directory-plus-eligibility scans each read 15 streams, 42 artifacts and 53,013 artifact bytes before the correction. Two equivalent fresh-fixture scans after read 12 streams, 36 artifacts and 43,716 bytes. All remain ineligible for execution. Directory cost is unchanged. Elapsed observations were 87.7/93.1 ms before and 81.6/78.1 ms after; this small uncontrolled timing sample is not an app speedup claim. Delivery scanning is excluded.

The regression fails before the change. Final targeted runtime, legacy cancellation, completion notice, notification and new scan tests pass: 76 tests, with 23 subtests reported separately. Ruff F checks pass. The tests prove that a later resource-state change or corrupted artifact is still detected, and unsettled blocked/cancelled children still prevent admission. Original line endings and `pyproject.toml` remain unchanged. No real model, app/UI launch, credential access, build or installation was needed for this slice.

Self-audit: `NestedWorkflows.cleanup_pending` returns false for every accepted state before inspecting descendants. The removed call therefore contributed no accepted-workflow cleanup proof. The retained `completion` reconstructs and validates current completion material, including live resource and descendant checks. Each subsequent scan repeats that validation. No persistent memo, time-based invalidation, permissions or saved-state format was introduced.

This partially addresses `SA-WORKFLOW-TERMINAL-HISTORY-RESCAN-01`; it does not close the larger issue. Full historical validation still repeats, and a broader cache would need explicit dependency, corruption and restart handling. The measured limited improvement is preferable to adding that complexity without a larger justified profile.

Next: one bounded source-UI correction request to Sol 6.1 using C1053's saved local outputs and exact source. This is new operator-requested correction, not a relabelled comparison or an autonomous recovery claim. No local worker will be rerun. Review quality and reliable final delivery remain the important limits.
