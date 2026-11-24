# C1085: remove unnecessary full-source scanning from Govern

Opening or refreshing Operations / Govern now uses the current self-model's verified implementation status and self-build availability. It no longer separately repeats implementation verification or hashes the full self-build source tree just to display that availability flag. Actual candidate creation, qualification, explicit source checks and their permissions are unchanged.

## Diagnosis and result

C1083's saved request metadata identifies the timeout: the self-model UI request completed in 643 ms, while the parallel `self_build.manage` status request completed in 31,183 ms, beyond the UI's 30-second limit. The workbench waited for all three requests and therefore hid already available self-awareness information. The old browser journal independently names `GovernanceClient.selfBuildStatus` at the timeout.

The status handler calls `assembler.inspect_base()`, which reads and hashes the configured source tree. The workbench only uses its `available` flag; that exact live property already exists in the self-model. Implementation verification is also already included in that response. Using one response avoids both redundant operations and displays a coherent observation without a cache or longer timeout.

## Verification

- 56 final UI tests pass. The new regression fails on the old source because it invokes the redundant reads and waits for the full scan. It checks both first rendering and explicit refresh, including changed generation/availability. The existing pending/failure test still proves checkpoint controls remain usable if the self-model fails.
- One visible headed Edge session used AR's BrowserControlRuntime and the isolated source app. Govern rendered, an explicit refresh worked, and both screenshots were inspected. The runtime facts, unrefreshed source-index label and separate explicit controls remain legible.
- Exactly two self-model requests occurred: first read 7,257 ms and explicit refresh 405 ms. Both returned 200. No full self-build scan or duplicate implementation-status request occurred. These are observed request durations, not a universal speedup claim or end-to-end paint measurement.
- The first screenshot shows a temporary live-update retry banner; the later facts screenshot shows Ready. This change is not claimed to diagnose that separate transient stream condition.
- App shutdown was requested and confirmed through the UI. Browser cleanup, closed app port, no owned app/model processes, zero active isolated broker reservations and the unchanged resource configuration were checked.

## Scope and handoff

Only `src/agent_rocko/ui/work-operations-workspaces.js` and its focused UI test changed. Unchanged line endings were preserved. No model calls, full build, install, activation, permission, routing, API or self-build backend change occurred. Test startup uses the previously documented source-development dependency check, not an immutable installed-image qualification.

Evidence: `artifacts/maintenance/harness-govern-read-efficiency-20261013/`. The C1083 timing extract, source originals, baseline failure, final tests, visible UI journal/screenshots, current request timings and cleanup checks are retained. Earlier evidence is untouched. C1084 finalization recovery is separately sealed.

Next work stays on local worker delivered quality and useful concurrency. C1080 remains a failed comparison; a blanket textual-tool-call rejection would incorrectly reject deliberately requested literal examples. Any wider contract must preserve that distinction and historical runs. No unchanged model retry is justified solely by this UI correction.
