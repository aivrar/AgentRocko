# C1116 — show saved coding permission while work is active

C1115 exposed a real UI gap: after the host saved a new coding permission, the open panel still said no saved permissions until manual refresh or turn completion. The user could not immediately see its revoke control.

The panel now refreshes on the existing confirmed workspace-authorization activity for the active request. It queues behind an older in-flight status read, coalesces repeated snapshots, defers closed-panel reads until reopening and does no further work after unmount. It introduces no timer, polling, API, permission or execution change.

Verification: the regression first failed on old source. Final source passes 72 targeted UI cases covering the new race/unmount behavior, continuation and conversation-client state. The original bug was observed in the real source UI; the corrected event sequence is tested using the UI module, not claimed as a second live-model run. C1115 finished before the production edit.

Development correction: the prepared helper assumed CRLF while the saved original actually uses LF. Its assertion refused the edit; an accidentally subsequent test invocation remained red on unchanged code. The helper was corrected to preserve LF, then final tests passed. Both failed and final logs remain.

Changed files:
- `src/agent_rocko/ui/workspace-task-permissions.js`
- `tests/ui/workspace-task-grant-refresh.test.mjs` (new, included in receipt)

Evidence: `artifacts/maintenance/harness-workspace-grant-refresh-20261014/manifest.json`. No build, install, policy/catalog update or new authority.
