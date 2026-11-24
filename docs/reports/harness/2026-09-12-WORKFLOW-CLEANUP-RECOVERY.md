Agent Rocko: workflow cleanup recovery, 2026-09-12

This slice closes RECOVERY-LATCH-01: workflow execution could remain stopped after
a cleanup failure even when its exact resources had subsequently become clear.
The new explicit recovery action verifies current ownership and resource evidence,
records the verification durably, then permits the workflow service to resume.
It neither reruns the terminal workflow nor rewrites its historical result.

Recovery requires stopped runtime threads, terminal workflow and workload records,
the existing exact job/driver/supervisor execution locks, clear fenced reservations,
and clear descendant ownership. All proof locks must release successfully before
the durable acknowledgement. Live owners, missing evidence, mismatched fences,
unattributed failures, failed lock release, expired admission and failed audit writes
retain the stop. Multiple affected workflows must each pass verification.
The recovery action does not release capacity, kill processes or infer unknown
external outcomes. Existing resource-recovery rules remain responsible for those.

The API accepts `orchestrators.manage` action `recover_workflow` with a workflow ID,
using existing permission and admission checks. The native workflow panel displays
"Cleanup needed", an inline explanation, and "Verify cleanup" only for an affected
workflow. Its existing single-flight request handling prevents duplicate clicks;
active or unfinished workflows cannot be verified. No toast or new polling system
was added. This is explicit operator/API recovery, not automatic model-driven recovery.

API-REQUEST-DOC-01 was also found and repaired: generated public self-build request
documentation omitted the installed `baseline` and `review_summary` actions.
The official generator refreshed the request schemas, OpenAPI and API manifest,
including the new recovery action. Routing and model tool policy remain unchanged.

Qualification passed 76 distinct backend checks and 122 UI checks. Backend coverage
includes 12 new recovery cases, workflow runtime/API integration, existing real
process-exit/reopen cases, fenced resource recovery and shutdown feedback. Providers
in these checks are deterministic fixtures; no model reliability claim follows.
The native UI recovery demonstration uses the installed production component with
clearly labeled simulated clients, avoiding any mutation of a real workflow.

Passing results were retained instead of rerunning the whole batch. Source155 passed
68 backend cases before an old API test failed on its stale example count. The API
test also had an obsolete expected action set; it now checks the actual capability
scope and required actions. All 8 API cases passed on source157. Product bytes are
identical across source155/156/157; only that test changed between them. The 122 UI
passes from source155 therefore apply to installed157. Development also corrected
an incorrectly derived lock key in a new test and an old UI test that rejected
running receipts already supported by installed148. These were test defects.
The Windows result printer encountered an encoding error after a successful UI run;
the saved successful test receipt was reused, without rerunning the tests.

Source157/native141/guardian112 is installed and accepted. Normal native shutdown
returned HTTP 200; exact native processes exited and the AR distro stopped. There
was one installation (37.179s), with installer and installed verification exit 0.
The installed source manifest is
`014373e5c4652ecaf227ed774e380cb0acf2e99b45429ac3e108ec689b4679d7`.
Launcher11812 started at `2026-09-12T09:05:04.0999906Z`; routing2.13.0/discovery7
and the native/guardian executable hashes are unchanged.

Native acceptance observed Ready after 102.736s and completed after 125.303s from
observer start. The observer began after launch; these are not cold-start timings
or evidence of a startup optimization. There were no page errors and all four
tracked resource counts were zero. Playwright clicked the installed Verify cleanup
control in the labeled simulation: one exact request, the control disappeared,
and the historical blocked result stayed Needs attention. The fixture was disposed
and removed. Normal Chat was restored with an empty draft; before/after recovery
and Chat screenshots were inspected. No live workflow was mutated by this UI check.

Time scope: started 08:37:56 UTC; native acceptance and all three screenshot
inspections finished by 09:09:20 UTC (about 31.5 minutes), before final documentation.
No new model calls, local-model loads or OpenRouter spending. Passing checks were
reused across test-only corrections; there was no broad suite or model rerun.
The existing native lifecycle helper now supports the optional simulated recovery
check, so this did not introduce another browser or a separate helper framework.

These changes improve recovery but do not establish a 10/10 unattended harness.
Hard-interrupted self-build baseline journals, the prior unresolved interpreter crash,
broader nested/CLI interruption cases, long-session/context/archive and large-state
robustness, startup/read latency and representative unattended lifecycle acceptance
remain open. Four-distro/UI/creative completion is a separate backlog.
The current Chat screenshot also retains literal Markdown and shows long response
lines extending beyond the visible message area. Record the wrapping/clipping
observation with the existing UI presentation backlog; this slice did not change
chat rendering or attempt another unrelated UI redesign.
The retained engineering ratings remain about 8/10 capability and 7/10 dependable
general unattended operation; they are judgments, not completion percentages.

Evidence:

- [Combined qualification and byte-identity record](../../../artifacts/qa/harness-readiness-20260907/qualification157-combined.json)
- [Backend source155 results](../../../artifacts/qa/harness-readiness-20260907/linux-preflight155.txt)
- [Final API results](../../../artifacts/qa/harness-readiness-20260907/linux-preflight157.txt)
- [UI qualification](../../../artifacts/qa/harness-readiness-20260907/ui-preflight155.txt)
- [Clean native and distro exit](../../../artifacts/qa/harness-readiness-20260907/native154-stop-confirmed157.json)
- [Installation verification](../../../artifacts/qa/harness-readiness-20260907/install-preflight157.json)
- [Native acceptance](../../../artifacts/qa/harness-readiness-20260907/native157-acceptance.json)
- [Native recovery UI before verification](../../../artifacts/qa/harness-readiness-20260907/native157-cleanup-needed.png)
- [Native recovery UI after verification](../../../artifacts/qa/harness-readiness-20260907/native157-cleanup-verified.png)
- [Native Chat after verification](../../../artifacts/qa/harness-readiness-20260907/native157-chat.png)
- [Readiness scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md)
