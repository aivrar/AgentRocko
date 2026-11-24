# Browser concurrency corrections - C1019

Three bounded transport reliability fixes are ready in source. They preserve destination checks, resource ceilings, tool permissions and saved results.

- TCP relays now use an owned `DefaultSelector` instead of `select.select`. Linux sockets with descriptors above 1,024 can stream normally. Both 64 KiB direction buffers, half-close, policy-generation cancellation and owner shutdown remain bounded.
- DNS admission now waits for one of the existing four slots within the same absolute deadline used for resolution. Admission wait and result wait cannot each consume a separate five seconds. No result cache, extra DNS thread, private-address exception or hostname connect was added.
- If a resolver thread cannot start, its reserved slot is released. A stalled running libc lookup still keeps its slot until it actually finishes; timeouts do not spawn replacement threads without bound.

## Evidence and self-audit

Windows: **53 passed, 3 Linux-only skips** on final source, covering new DNS behavior, existing proxy/driver/idle cleanup and browser policy. Linux: **6 passed**, including real relay sockets above 1,100 for streaming/EOF, policy cancellation and close. The test child alone raised its soft descriptor limit to 2,048; this is not a claim about the app server's observed descriptor count. The DNS pressure fixture drives six concurrent URL/connection checks through four slots, and separately proves start-failure recovery and mixed-address refusal after a timed-out lookup.

Before the source changes, the pressure and start-failure cases failed on Windows; all three high-descriptor cases failed on Linux. Initial Linux runner preparation missed the existing `py` shim, then the default low descriptor limit skipped the three cases. The corrected child-only fixture genuinely reproduced them before the fix. An initial final-suite command named a nonexistent old test file and ran no tests; the corrected command above ran the final files. These setup errors and logs are retained, not counted as passes. No package install/download was used: the existing pure Python test runner was copied into test scratch.

The two existing production files retain every unchanged line ending, and the new test is recorded. Source hashes and complete preimages are in `source-changes.json` and `preimages/`. No published tool/API/routing definitions, dependencies or pyproject bytes changed. No full app build or installed acceptance occurred. C104/C105 shadow letters and reports were read and hash-ACKed; only fully read incoming letters were archived. Further acknowledgment-only exchanges were explicitly declined.

## Native runtime boundary

This does not claim that either conditional concurrency bug caused R5's browser failure. That run used the previous imported source. R5's exact timeout/resource refusals and later DNS timing variability remain in C1018. On a fresh source app with these fixes, the first browser initialization again exceeded its 30-second limit; no model retry was sent.

A subsequent observation-only source launcher traced the real driver call without changing results, deadlines or authority. It completed driver startup in 13.757 seconds, app session admission in 15.794 seconds, public navigation to the official tomllib page in 3.172 seconds (HTTP 200), and clean close in 0.900 seconds. The ten-second trace shows the browser thread inside Playwright's asyncio event loop while the AR request thread waits for readiness. A separate native standalone driver started in 0.993 seconds and closed cleanly. These differing observations do not establish a common cause, an all-cold-start fix or a concurrency throughput ratio. The standalone diagnostic emits harmless Chromium environment warnings; its saved stdout confirms open/clean despite the PowerShell stderr wrapper's exit indication.

The model retry will be a separately recorded R6, after this successful native browser check and explicit worker loading. That setup is operator assistance. No model ran in the concurrency regressions or browser diagnostics. The current diagnostic source UI remains open for the broader operation.

Packet: `artifacts/maintenance/harness-browser-concurrency-20261012/`. The seal includes the final source/preimages, actual regression logs and selected completed diagnostics. Active source/UI logs, the mutable trace and the scratch test-runner copies are excluded. Earlier HTTP handling in the legacy news article reader and textual non-answers on open-tool turns retain their separate limitations; this slice does not silently widen its claim to them.
