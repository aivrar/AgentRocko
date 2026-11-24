# Provider failure status and startup evidence — September 13, 2026

Source222 is installed, identity-verified and accepted in the native app. Codex
directly repaired the harness. Native197, guardian171 and routing2.14.0 remain in
use. No model requests, endpoint spending, AR self-build or repeated live trials.

## Fixed: HTTP-ERROR-BODY-222

After receiving a terminal non-success status, the OpenAI-compatible adapter read
an error body whose contents it discarded. A server that sent its status but
stalled the body made AR wait until its deadline and report timeout, concealing
the already known rejection. This delayed failure handling and resource release.

The adapter now raises the received upstream status immediately and closes the
response and connection through the existing finally path. Existing bounded 429
retries, cancellation checks, original deadline and uncertain-outcome protections
are retained. No automatic replay of 401/503 or arbitrary failed requests is added.
This applies to hosted and local OpenAI-compatible endpoints; it is not a change
to CLI execution or an assertion that all provider failures are solved.

An actual local HTTP server reproduces the old bug: 401 headers followed by an
unfinished body yielded timeout. Source221 preserves that failing test receipt.
Six new cases cover 401/429/503 with streaming on and off. Source222 passed all
125 focused provider, retry, deadline and failure-receipt checks in 20.56s
(20.766s including the test runner), with no surviving test threads. No full
suite or paid model qualification was repeated.

## Installed verification

Normal native shutdown confirmed empty draft and zero tracked resources, then
the exact native processes and distro exited. Complete qualified-bundle install
took 24.780s. Installed verification passed; manifest SHA256
`22fc9e8d791e07a453232b14dd3a1a3f7c58668aa644e4116a8993ed15bc6571`.

Native acceptance passed in 177.874s, with Ready observed after
129.209s. Saved trial65 repair/approval feedback remains visible,
Chat is idle with empty draft, no page errors, and all four resource counts zero.
The native screenshots and receipts are retained. Trial64/65 were not rerun.

## Startup remains open

Prior source220 saved diagnostics place the listener at 101.346s after launch,
with 22.891s in master-capsule restoration and Ready observed at 144.965s. Time
before the Python server and time while connecting the UI also contribute.
Source222 captured browser resource timings during the required install restart,
without issuing additional probes or requests. Its slowest completed requests:

- `/api/ui/v1/product/state`: 13.099s (started 7.071s after navigation).
- `/api/ui/v1/settings`: 4.563s (started 2.500s after navigation).
- `/api/ui/v1/orchestrators`: 2.784s (started 7.066s after navigation).
- `/ui/vme-client.js`: 1.259s (started 0.580s after navigation).
- `/ui/tts-client.js`: 1.258s (started 0.580s after navigation).
- `/ui/workspace-registry.js`: 1.258s (started 0.581s after navigation).
- `/ui/work-view-model.js`: 1.257s (started 0.580s after navigation).
- `/ui/settings-client.js`: 1.256s (started 0.580s after navigation).

The document load completed in 2.179s after navigation. Settings took 4.563s;
the initial Product State request took 13.099s, including its streamed response.
Code inspection confirms this route collects a bounded snapshot before emitting
its first event; it does not deliberately hold a long-poll timer. These totals
include auditing and collection, so they do not identify the individual provider
responsible. The next performance investigation should time initial operation,
artifact and graph collection separately using this saved launch as the baseline.
No larger asset-loading rewrite is justified by this browser capture.

Source222 saved server milestones:

- lifecycle: 0.585s; reached at 60.562s after launch.
- operation_directory: 6.140s; reached at 84.188s after launch.
- master_capsule: 21.332s; reached at 105.752s after launch.
- listener: 0.184s; reached at 108.500s after launch.

These are operational observations on the portable E: runtime, not a controlled
performance benchmark. Removing an unused provider-error read does not speed up
startup. Full integrity verification, audit durability and ownership checks remain
enabled. Previously withdrawn persistent-writer and ineffective cache experiments
were not repeated. No database migration, vacuum, drive move or Windows tuning.

Remaining boundaries: startup/storage latency; full agent-graph export size;
unexplained historical interpreter crash; recovery for unsupported legacy or
out-of-containment processes; and representative unattended model reliability.
Linux CLI launch-gate, hard-exit and detached-child recovery already has source170
evidence, so it was not reopened or rerun. Ratings remain 8/10 capability and 7/10
dependable unattended use, not completion percentages. No 10/10, complete TQ or
four-distro completion claim. Broader app construction remains deferred.

Evidence directory: `artifacts/qa/harness-readiness-20260907`. Key receipts:
`linux-preflight221.*`, `linux-preflight222.*`, `install-preflight222.*`,
`native220-stop-confirmed222.json`, `native222-acceptance.json`,
`startup220-saved-trace.json`, `startup222-saved-trace.json`,
`native222-repair-rounds.png`, and `native222-chat.png`.
