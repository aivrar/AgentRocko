# C1029: bounded browser startup diagnostics

Browser lifecycle records now include fixed-name monotonic phase timings. Successful opens report availability, resource admission, total driver initialization and ready wait; the built-in Playwright backend also reports proxy setup, SDK start/import, launch, context and page creation. Close records include join, driver close and resource release. A failed open captures the still-running phase before cleanup; a later cleanup record does not convert that failure into success.

Measurements stay in memory until the existing lifecycle log is written. There is no disk write per phase, no raw URL/argument/error text, and only thirteen permitted stage names. Nested/overlapping timings are explicitly labelled and must not be added as elapsed time. Custom factories retain their old signature and get the aggregate driver interval. Public responses, schemas/catalogs, admission rules, deadlines, cancellation and lease retention are unchanged. The guard's sampling is included in admission, not falsely separated into its own measurement. This does not move admission outside the runtime lock or make opaque native constructors instantly cancellable.

## Verification

54 targeted tests pass on the final source, covering existing admission/containment/visibility behavior and new success, refusal, cancellation, timeout, late cleanup, bounded fields and both factory backends. The first run had four test-fixture failures because its fake logger did not satisfy the production logger type check; the fixture was corrected without weakening that check. F-class lint is clean. Unchanged source lines preserve their original endings; pyproject.toml is unchanged.

One no-model Linux/PW1.60 runtime check used the actual broker, fresh host-pressure guard and actual operation-log writer. No source app or model was started. It opened in **17.588 s**:

| Recorded stage | Seconds |
|---|---:|
| Availability | 0.141 |
| Admission, including host check | 1.643 |
| Playwright import/start | 3.393 |
| Browser launch | 7.964 |
| Context | 0.224 |
| Page | See exact native record |
| Total driver / overlapping ready wait | 15.768 / 15.768 |

The official Python page returned HTTP200 at the requested origin. Saved actual descendant argv contains the appended unquoted mapper; the native log has no mapper parse failure and records exit0. This extends C1025's parsing observation to the named Linux backend; it is not an all-DNS-egress proof. Normal close released the lease; no worker/resource remains, and the probe exited0.

This measurement explains this one launch, not all historic delays. It is neither a controlled cold-start speedup nor full installed-app acceptance. Timing evidence still lacks a separate sampler interval and does not change the total startup budget. No additional model trial is justified just to improve the number.

## Files and remaining work

Source: `src/agent_rocko/browser_control.py`, `src/agent_rocko/browser_startup.py`; regression cases: `tests/foundation/test_browser_startup_phases.py`. Packet: `artifacts/maintenance/harness-browser-phases-20261012/`, including preimage, exact native source hashes, real sanitized operation events, argv, tests and self-audit.

The broad harness objective continues. The startup-evidence finding is addressed at these named boundaries; the carried native-modal, typed proxy refusal, host-prefix cost, redundant-read freshness policy, resource-pressure qualification and mixed-artifact destination items remain separate. Next: inspect the current modal/action boundary and use the already-observed native dialog identity conservatively, without raising limits or guessing from focus/DOM order.
