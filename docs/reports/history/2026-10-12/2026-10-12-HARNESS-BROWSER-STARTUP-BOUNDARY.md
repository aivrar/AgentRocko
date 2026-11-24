# C1026: browser startup and accurate timeout reporting

The compact research integration attempt (R8) stopped before any model call. The Linux Playwright browser exceeded AR's 30-second initialization ceiling; no worker was loaded and no task was submitted. The response took 41.36 seconds including admission and cleanup. Later status showed no sessions, orphaned workers or resource reservations, and no owned browser children remained.

One further **no-model diagnostic**, with bounded thread phase logging and two stack captures, reproduced the timeout. The driver did complete initialization, but after the ceiling, so AR correctly closed it as late work. The trace separates Python/driver startup, Chromium launch and page creation. Profiling affects these timings: this is evidence of the phase and deadline boundary, not a trustworthy speed benchmark or an explanation of every earlier slow start. A stack also caught admission in the durable operation log; that is one observation, not a measured aggregate logging cost.

Two small source changes follow:

- Initialization now has a 60-second maximum. A shorter request deadline or cancellation still wins. Action/navigation limits, model budgets, admission, ownership and late cleanup are unchanged. This accommodates a slow healthy start; it does not make startup faster.
- A timeout now returns `browser.timeout`, while actual cancellation retains `browser.cancelled`. Both retain HTTP 408. Previously the service mislabeled every browser timeout as cancellation. No caller was found to depend on that misclassification.

The two timeout regressions fail before the edit. All **25 targeted browser and deadline tests pass** on final source, including cancellation, initialization failure, owner boundaries and resource cleanup. F-class lint passes, unchanged line endings are byte-exact, and pyproject.toml is unchanged. No distro build, installation, download, model call or permission expansion was part of this correction.

Cleanup: both owned visible UI controllers reported clean shutdown. R8's source wrapper exited 0. The profiled source wrapper returned 1 with native stderr, although its browser exited 0, the UI shutdown succeeded and owned source/browser processes were subsequently absent. This report does not relabel that wrapper result as a verified source exit 0. No credentials were copied, and unrelated GPU/browser workloads were left alone.

A separate Windows native probe found a constant-query candidate for modal snapshots: the body/root accessibility node points to the actual active dialog, including stacked/reverse-order and open-shadow-root cases. Production modal handling is **unchanged**. Stale observations, flat-tree/frame cases, unsupported backends and protocol bounds still require a complete implementation; there is no Firefox or universal actionability claim.

Reference packets:

- `artifacts/maintenance/harness-compact-research-live-20261012/`: failed R8 preflight, no model or owner creation.
- `artifacts/maintenance/harness-browser-startup-20261012/`: diagnostic, source preimage/final bytes, before/after tests and self-audit.
- `artifacts/maintenance/harness-browser-modal-20261012/`: bounded native candidate probe only.

R9 is the single fresh integration check on the corrected startup boundary, with the same minimal R6 task, local model, context and action allowance. It uses no profiling hooks. Its result will be recorded separately. Broader harness qualifications remain open; no rating increase is claimed here.
