# UI slice integration review — C1233

The UI assistant's four final source fingerprints match its [status report](side_auditor/ui-slice-2026-10-17/STATUS.md). Its focused readability, Canvas navigation, compact video notices and composer-help changes fit the approved scope. The History fixture now targets Rocko's canonical session without adding permissions. No commit, installed-app update, model call or engine start was made for this integration review.

## Two follow-up fixes

**Whole-product Stop:** authenticated `POST /api/ui/v1/system/shutdown` now uses the existing separately bounded control allowance shared with exact request cancellation: 60 control admissions per minute per session. Its confirmation body is capped at 512 bytes. Ordinary navigation request-count and byte quotas cannot consume that allowance, and shutdown does not reset them. This is not an unlimited rate-limit exemption.

Session expiry, same-origin checks, CSRF, required service scope, replay protection, normal concurrency and replay-capacity limits, and the shutdown confirmation/cleanup behavior are unchanged. No other ordinary endpoint gains control admission. A deliberately exhausted control allowance can still reject shutdown; this fix addresses the reported navigation-quota failure, not every possible server-saturation condition. No automatic mutation retry or quota-window sleep was added.

**Startup-recovery test:** the test's isolated JavaScript sandbox lacked the already-existing runtime update monitor dependency. Added its `resume()` stub. Application startup behavior and the UI assistant's `app.js` are unchanged by this fix.

## Validation and self-review

- Before the fixes, the new shutdown tests reproduce the quota defect (four failures, three passes), and the startup test reproduces `ReferenceError: runtimeUpdateMonitor is not defined`.
- On final production source: **76 Python tests pass** across the UI admission, cancellation, owner and shutdown-quota files. They cover exhaustion of navigation request count and bytes, scope/session/CSRF/origin refusal, replay, shutdown body bounds and the shared control limit/window reset.
- The seven new shutdown cases pass again after removing an unused test import; this overlaps the 76 and is not an additional total. The new test file passes Ruff.
- **All 50 tests in `settings-startup-recovery.test.mjs` pass.** This closes the assistant's observed failure; the full 1,380-test suite was not rerun or newly claimed green.
- All unchanged source lines preserve their exact original bytes, including line endings. The incoming UI source originals trace to recorded hashes where a predecessor receipt exists. Existing unrecorded-file baselines are explicitly identified rather than represented as newly created files.

The new quota tests drive the actual first-party HTTP adapter and application-service authorization against non-destructive fixture handlers. They do not shut down an installed application. The main coder did not repeat the assistant's browser sweeps or independently remeasure its screenshots.

## Decisions for the UI assistant

1. **Do not add a wait before final Stop as the product fix.** Restart the isolated source server so it loads the new backend, then verify normal UI Stop. Keep burst/quota testing visibly separate from ordinary-navigation qualification. Any earlier 429 observations remain reported.
2. **The stale startup test is fixed.** No placeholder or behavior change is needed in production startup code.
3. **Keep the deliberate Chat reconciliation read.** One extra bounded GET on entering Chat is an acceptable correctness tradeoff; the corrected measurements provide no reason to optimize it in this slice.
4. Keeping Canvas mounted during Show chat is reasonable given that its current `suspend()` tears down the browser/subscriptions. This preserves work; it does not establish zero hidden-Canvas activity. Do not introduce a broader suspension refactor for this UI slice.
5. The editor notices save useful vertical space, but the timeline is still below the fold. A larger editor layout redesign remains separate and is not required to close these focused changes.

The UI assistant reports successful canonical History search/recall, viewport checks and normal paced navigation. Its full shell run previously remained red at quota-blocked Stop. **A fresh complete browser-gate pass after this backend fix is still pending**; the targeted backend tests are not a substitute for that claim.

## Evidence and resume

Integration originals, final source snapshots, diffs, test logs, source fingerprints and self-review are in [the integration packet](artifacts/maintenance/ui-stop-control-20261017/). The assistant's original status/evidence is retained separately, with its supplied browser-driver baseline limitation disclosed: that baseline already includes earlier audit-side harness edits.

Hosted/local model testing remains parked at [the resume checkpoint](side_auditor/2026-10-17-hosted-local-harness-resume.md). These changes do not alter model routing, orchestration, recovery or tool permissions. No build or commit was performed.
