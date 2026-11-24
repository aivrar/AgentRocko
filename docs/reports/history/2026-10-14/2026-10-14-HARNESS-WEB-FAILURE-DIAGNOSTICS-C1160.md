# C1160: keep the real web failure through cleanup

A cancelled or timed-out research page could be reported to the worker as "browser session was not found". BrowserControlRuntime had already removed the owned session while stopping it; BrowserResearch's final close then replaced the original failure.

The fix preserves that original exception only when cleanup reports that the session is already absent. A successful read still fails if cleanup is missing. Other cleanup errors remain visible. Session ownership, cancellation, stop/join, resource release, DNS policy, approval, tool catalogs and limits are unchanged. This corrects diagnosis; it does not promise to cure the network failure or make the incomplete C1159 comparison succeed.

Before the change, both cancellation and timeout regression cases fail with the wrong exception. After the final edit,50 targeted cases pass in17.23s across the new cleanup regression file, research workflows and the public page reader. The new cases use the real BrowserControlRuntime with an event-controlled fake browser driver and verify close/activity-stop/lease-release. Negative controls cover successful-page cleanup failure, an unrelated exception already being handled by the caller, and a different cleanup failure. Exact command/exit and pre/post hashes are recorded for both test invocations. No production/test edit followed the successful run.

Self-audit: unchanged source lines retain exact bytes and line endings. No tool/routing version or dependency change; no app build, model call, UI relaunch or installed-app claim. Generated fixture directories are retained and inventoried outside the evidence manifest; no alternate deletion was attempted. C1159's live history and sealed packet are unchanged.

Next: inspect the completion-turn choice of approval-gated generic management instead of the existing same-task coordination tool. Keep permissions unchanged; prove any proposed tool-preference correction offline before another model call.
