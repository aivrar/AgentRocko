# C821: Speech waits for capacity without wasting generation attempts

2026-10-09. Source-only resource reliability follow-up to C820 and shadow CL88 / SA-SPEECH-EFFECT-REFUSAL-01. The original creative operation remains open.

## Result

A fresh host-pressure refusal immediately before native Speech work is now a typed HTTP503 with `native_effect_started:false` and the exact worker identity. It is issued only after the resource owner's allocation check, fresh headroom observation, and a second ownership check all succeed. Expired or uncertain allocation is not a retryable host-pressure refusal.

The gateway keeps the same worker reservation and assignment across these refusals, with 0.25/0.5/1/2-second capped backoff and a30-second pressure deadline. Cancellation is checked during waits and before dispatch. Exact worker object, PID, process birth token, busy state and job reservation must still match before every retry. A replaced/reassigned worker is neither dispatched nor released by the old waiter. Verification uses a unique reservation ID; release is through the existing atomic registry method.

A resource wait ending is a distinct chunk error and does not spend generation-quality retries. In particular, a verification pressure failure does not synthesize the audio again. Existing verification-unavailable infrastructure retries were already separate before this change; no claim that all verification failures previously regenerated audio. Generic503,500, actual native errors and ambiguous transport failures are not retried by this new no-effect mechanism. Existing transport recovery remains unchanged.

The30-second wait limit can include the last bounded network/headroom probe, so it is not a hard end-to-end wall-clock limit. A job with persistently insufficient capacity reports a recoverable resource error instead of waiting forever. This does not promise preemption or mid-inference resizing of native jobs.

## Verification and self-audit

-67 existing/new focused cases passed on the first implementation. After adding reservation reassignment protection, the broader run had67 passing and2 new test-fixture failures (a Python class-scope name lookup before invoking product code).
-Only the affected13-case test file was rerun after fixing that fixture:13 passed in4.26s. Thus69 distinct cases are passing against final product code, not80 or147. The other56 tests already passed on the final product bytes.
-Ruff on all six source/test files passes. No full suite, application build, installation, model call, GPU load or deliberate saturation.
-The regression fixtures execute the real worker endpoint/gateway functions and actual registry release code with network/framework stand-ins. Native framework imports are stubbed before function creation. They cover typed refusal, stale allocation, cancellation, timeout, worker reassignment, successful retry without duplicate assignment, and no generation retry on verification pressure.
-Self-audit found and corrected a missing job-reservation check during the new wait before sealing. All unchanged lines retain original bytes. The routing policy, catalogs, dependencies and configuration formats are unchanged.

## Limits / next

This is targeted source verification. The prior C817 live CPU Whisper lifecycle remains evidence for placement/cleanup, not a live test of this new pressure branch. No claim that the original CPU100% desktop freeze is diagnosed. Native per-operation memory remains estimated rather than a hard OS ceiling.

Shadow080907 and all six linked reports were fully read and archived unchanged. The monitor overhead and legacy/independent throughput observations remain separate qualifications; no stale healthy-result cache was added. Continue the original creative checklist using the updated source, preserving unrelated desktop workloads and all earlier finished media.

