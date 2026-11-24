# C1204: wait for temporary local recovery capacity

The harness now waits within its existing resource-admission deadline when pressure has cleared but the temporarily reduced concurrency limit is still occupied. This fixes the pre-dispatch refusal observed in C1203 without retrying a model call or weakening resource protection.

## Change and boundaries

Two production files change: `inference_model_fleet.py` implements the bounded permit wait, and the actual generation-bound executor in `model_route_execution.py` opts in. Direct/manual fleet callers retain their existing immediate busy response. Physical full-slot rejection is still immediate.

Headroom and recovery capacity share one existing 30-second budget. Fresh observations, gradual recovery, release/cancellation, remaining execution time and exact generation/configuration/supervisor fences remain. Waiting does not claim a durable invocation or call a model. The existing cleanup releases the owned permit once, including failures after acquisition. Completed replies replay without a fresh observation or model call. No old failed/prepared record is reset.

## Verification

The final cohort passed **96 tests in 26.32 seconds**. It covers the real resolver/executor path, a healthy recovery interval, an active call draining, cancellation, expiry, generation change, no pre-dispatch claim, completed replay, existing lifecycle and physical capacity behavior.

The retained original modules fail the new checks. An initially broad generation-error assertion could also accept the old capacity error; it was strengthened to require `generation_changed`, then rerun against the originals together with the added drain case: both fail as intended. The final five cases pass. Earlier broader-draft tests are retained for honesty but are not added to the final total. Final test identities match all three delivered files.

Self-audit checked permit ownership and failure paths. The initial draft's status-projection and old direct-API test edits were restored byte-for-byte after the shadow review; only the two production files and one new regression file are delivered. Unchanged source lines must remain byte-exact at sealing.

## Audit intake and next work

C217's full report and both waiting messages were whole-read and retained as FULL287. Its C1203 evidence, blocked-result classification and output corrections are accepted. Its later allowance to change the general adaptive-refusal contract is unnecessary: the narrower harness opt-in fully addresses the observed failure and preserves direct callers.

C1203 remains blocked, with no independent reviewer run. Its saved runtime answer needs scope/denominator/citation corrections, and its missing CLI analysis still needs completion. The next useful operation is a limited continuation using that saved work, followed by an actual independent review; it must not rerun the accepted C1201 utility or claim an unassisted original pass.

No model, browser, app, build, installation, provider setting, routing policy, tool catalog, permission or schema change occurred in C1204. All owned runtimes remain stopped. Ratings and the existing 11 open / 23 source-scoped closure counts remain unchanged.

Evidence: `artifacts/maintenance/harness-recovery-admission-wait-20261015/manifest.json`, `final-harness-tests.txt`, `final-harness-test-identities.json`, `self-audit.json`, `shadow-c217-full-intake.json`.
