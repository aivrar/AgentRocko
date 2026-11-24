# C1047 — Browser admission without serializing other sessions

The browser runtime previously held its shared lock while requesting and binding a resource lease. Slow admission therefore delayed entry to commands, close and capacity checks for unrelated sessions. The fix reserves capacity under that lock, performs admission outside it, and rechecks shutdown, cancellation and deadline before starting the worker under the lock.

Shutdown waits for the admission decision within its existing five-second close allowance. It never joins an unstarted thread or reports a still-pending admission as clean. If that allowance expires, the pending record remains tracked; admission returning later cannot launch a browser and releases its lease. Release failures remain visible and retryable. The same bound is shared with worker join, rather than adding another five seconds. Existing resource sampling, thresholds, grants, owner isolation, per-owner/global capacity and command serialization are unchanged.

## Verification and self-audit

- Eight deterministic new cases reproduce failures before the source fix: other-session snapshot/close/capacity blocked on admission; shutdown blocked during admission or binding; cancellation/deadline allowed an unnecessary launch; failed-release cleanup involved a worker that should never have started.
- Final source passed 55 targeted cases across admission, browser control, startup phases, idle maintenance, completed-action preservation and deadline diagnosis. Three additional startup/shutdown cases plus stronger exact-lease assertions brought the new file to 11 passing cases. **58 distinct cases** cover the final source and final tests; the unchanged 47 cases were not repeated.
- Tests use controlled events and the real resource broker with isolated databases; no live browser, model, WSL, downloads or app builds. The first test collection failed because its fixture import omitted the test package; this was corrected before the eight-case before run. All logs are retained.
- Startup thread failure and binding failure release the exact lease. Shutdown completes cleanly if admission returns in time, and reports pending cleanup if it does not. Failed release keeps the lease visible until a later successful retry. No active lease/activity remains after successful cleanup.
- F lint passes; unchanged source lines retain their exact endings. Self-review traced reservation capacity, start versus shutdown ordering, both admission/binding failures, late cancellation, bounded wait and orphan cleanup. No tool catalog, model prompt, API contract, resource threshold or policy changed.

This removes a demonstrated shared-lock serialization boundary. It does not establish an end-to-end speedup or explain R14's missing host observation. R15's accepted research and failed CLI delivery remain unchanged. The next work is the outstanding delivery/recovery boundary and broader harness qualification, without rerunning accepted research.

Evidence and exact preimage: `artifacts/maintenance/harness-browser-admission-concurrency-20261013/`. Source: `src/agent_rocko/browser_control.py`. New tests: `tests/foundation/test_browser_admission_concurrency.py`. Shadow finding: SA-BROWSER-ADMISSION-RUNTIME-LOCK-01 in C117; follow-up requested through the shadow mailbox.
