Agent Rocko: actual main-orchestrator coding trial, 2026-09-10

The main Rocko conversation created its own Codex author, Grok reviewer and workflow,
received the terminal result automatically, and released the work resources. The author
produced a qualified repair on the second attempt. Independent review did not finish,
so this slice does **not** establish successful unattended coding or 10/10 readiness.

| Milestone | Result |
|---|---|
| Direct harness repair | Source152 installed and accepted; 39 focused checks passed. |
| First actual-main attempt, main39 | Blocked after 403.066 seconds; no candidate. |
| Second actual-main attempt, main40 | Qualified candidate; reviewer timeout; final result delivered after 769.733 seconds. |
| Candidate qualification | All three required checks passed; 6 harness and 71 candidate tests, no failures, errors or skips. |
| Native UI and cleanup | Final screenshot inspected; main result visible, empty composer, no page errors; all four resource counts zero at completion. |
| App repair integration | Pending independent review. Candidate remains isolated; installed media source is unchanged. |

The task was a real media-plan defect: Python treats `True == 1`, allowing a boolean
schema version despite the published numeric contract. Rocko authored a small boolean
guard and behavioral tests while preserving valid numeric `1` and `1.0`. The retained
candidate is `candidate-plan-bde0ade32447ccc7654d5ce57c411157`, tree SHA256
`39ac9f6352f6506916f1855585409e7036558ac05422947c5e092316099de99f`.

The first attempt exposed DISCOVERY-01. An author confused an API action with a tool
name; schema discovery classified that lookup miss as an authorization denial. The
main's stop-on-authorization instruction then prevented recovery. Source152 returns a
scoped lookup error with catalog guidance for absent and hidden tool names. Actual
execution permissions and legacy discovery versions remain unchanged. Focused tests
cover lookup recovery, real authorization denial and reopening saved work without
another model call. Main40 proceeded successfully through authoring, but did not
repeat that lookup miss; live recovery from the new error is not claimed.

Two next priorities are now supported by concrete evidence:

1. **BASELINE-01: expose managed baseline test execution.** The main required evidence
   that the new regression fails against the original source, but the author could not
   find a tool to produce it. I executed the exact candidate regression against the
   unchanged installed module: its two boolean-True checks failed as expected, with no
   test errors, in a 0.250-second command. This was tester verification only; it does
   not count as AR performing that step or completing review. The harness needs a
   bounded, isolated action with source/test identities and retained result evidence.
2. **REVIEW-EFFICIENCY: reduce repeated evidence reads.** Grok 4.6 at xhigh reasoning
   completed five responses consuming 236.447 seconds of reported response latency;
   its sixth response hit the 300-second reviewer deadline. Sixteen successful tool
   calls included overlapping diff, full-file and qualification-log reads. The main's
   assignment requested these evidence types separately. Improve the initial review
   handoff and concise evidence summary while keeping full evidence accessible. This
   is an observed inefficiency, not proof that duplicate reads alone caused the timeout.
   Do not treat another blind retry or a larger deadline as the fix.

The qualification log was reconstructed from saved pages and its complete SHA256
verified before accepting the recorded counts. Containment cleanup completed without
remaining leaves or resource-limit events. The candidate has no independent review;
the main accurately reported the blocked outcome and did not promote it.

This slice used two live attempts and one installed harness correction. Existing
candidate qualification was reused; no broad suite, third model trial, local-model
comparison or OpenRouter call was added. Two native-shutdown observer mistakes were
corrected before any shutdown action and retained in their receipts; they were QA
helper errors, not app-dialog defects. Older readiness issues remain open.

Installed state: source152/native141/guardian112; default routing 2.12, discovery 6.
Source manifest SHA256:
`19a1e57a151a8bdf01513a94197e72d1bc6e5576f16002e6e8fa83f60957d47f`.
Install completed in 28.922 seconds; native Ready in 175.598 seconds and full acceptance
in 195.626 seconds. No pending model trial or installation remains from this slice.

Evidence:

- [Final workflow and resource observation](../../../artifacts/qa/harness-readiness-20260907/native-main-media-20260910-40-observed.json)
- [Canonical main40 audit: 202 events and 76 artifacts](../../../artifacts/qa/harness-readiness-20260907/operation-audit-main40-final.json)
- [Verified qualification summary](../../../artifacts/qa/harness-readiness-20260907/main40-qualification-summary.json)
- [Tester-only baseline regression](../../../artifacts/qa/harness-readiness-20260907/main40-baseline-regression.json)
- [Reviewer response timings](../../../artifacts/qa/harness-readiness-20260907/main40-model-timings.json)
- [Final native-app screenshot](../../../artifacts/qa/harness-readiness-20260907/native-main-media-20260910-40-terminal.png)
- [Readiness scorecard and remaining work](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md)
