Agent Rocko: baseline evidence and review efficiency, 2026-09-10

Source153 is installed and accepted in the native app. It adds a governed baseline
test action and a concise review summary, and fixes normal-cancellation cleanup in
the existing sandbox launcher. The end-to-end main41 trial passed: the actual main
orchestrator created its author and reviewer, received independent approval, and
automatically returned the completed result to the native chat.

The baseline action reconstructs the candidate's original tree from sealed files and
hash-verified preimages, verifies the complete original tree identity, then overlays
only its changed regression tests. It runs those tests through the existing resource
broker and Linux sandbox. Original code and the sealed candidate stay unchanged.
Passing tests, assertion failures, test errors, skipped tests and execution failures
remain distinct. A reproduced regression requires actual assertion failures with
no errors or skips. The result is saved and reused; an interrupted start is never
silently replayed.

The reviewer summary reads exact saved log identities and returns concise test counts,
cleanup results and baseline evidence. Full logs and changed-file views remain
available for questions. Updated author/reviewer skills guide use of these tools.
New tools enroll through routing2.13/discovery7; previous discovery versions and
actual invocation permissions remain intact. Candidate execution still needs the
original task's grant, and a reviewer cannot execute the baseline action.

A real cancellation test exposed a cleanup defect: the process stopped but empty
owned cgroup directories remained. Ordinary SIGTERM handling now allows the
standalone launcher's existing cleanup path to run. The corrected cancellation test
passed with no remaining groups or work resources. This covers normal cancellation,
not uncatchable termination or the older crash-recovery issues.

| Verification | Result |
|---|---|
| Frozen targeted checks | 111 passed in 107.279s; no remaining test threads. |
| Existing qualification mode | 6 harness and 65 packaged tests passed; clean sandbox; 8.743s command. |
| Installation | 29.600s; installed-runtime verification exit code 0. |
| Native acceptance | Ready 149.337s/full 170.382s from observer start; no page errors; all four resource counts zero; screenshot inspected. |
| Saved candidate40 baseline | 6 tests, 2 expected assertion failures, 0 errors/skips; baseline plus summary 8.479s; no model call. |
| Actual-main workflow41 | Accepted in one round; final result delivered in approximately 692s (11 minutes 32 seconds); all four resource counts zero. |
| AR-dispatched baseline41 | 7 tests against original code; 2 assertion failures, 0 errors/skips; regression reproduced. |
| Candidate41 qualification | All three gates passed; 6 harness and 72 packaged tests, 0 failures/errors/skips; containment cleanup complete. |
| Independent Grok review41 | Approved; 6 successful tool calls, no full-file or full-log rereads; unchanged model/deadline limits. |
| Final saved audit41 | 168 events and 59 artifacts verified; missing artifacts 0; canonical writes 0. |

The candidate40 check used the new installed app action, dispatched by the tester.
Its prior successful qualification was reused, and its review remained null. This
proved the app capability but did not establish that a model would use it correctly.
Main41 subsequently proved that separate orchestration requirement for this bounded
repair. It was dispatched once; an observer timeout was recovered by reconnecting
read-only, without sending another task. The observer now reuses its application
client while polling to avoid repeated session opens.

The main orchestrator selected its own Codex CLI author and Grok 4.6 reviewer using
the configured xhigh reasoning. The author used the new baseline action, then
qualified one candidate. Grok read the concise summary and both complete changed
diffs, recorded approval, and completed its workflow review. Its six tool calls
compare with sixteen successful reads in the prior timed-out main40 review. This
is one successful case, not a general reliability estimate or proof that duplicate
reads were the entire previous timeout cause.

Candidate `candidate-plan-c70089b1822617838286203ccec738f4` has tree SHA
`94d7e13732f8ee97054fb78df0387c7f7207e2cf3f3cb7062ae2c043660bc558`.
Its source change rejects boolean media schema versions while preserving accepted
numeric versions 1 and 1.0. Its seven new tests also cover construction, serialization,
hashes, argument compilation, numeric bounds and immutability. Saved diff pages were
reassembled and their complete SHA values verified, then inspected directly.
The candidate is qualified and independently approved, but remains isolated:
the repair has not been integrated or promoted into installed source153.

The final message appeared automatically in the native app, with an empty composer
and no page errors. The post-delivery screenshot was inspected. Existing UI issues
remain visible: literal Markdown and a turn receipt showing the initial main turn's
3m 3s/eight tools rather than clearly explaining the full background workflow.
This extends the existing activity/feedback issue; it is not a new harness failure.

This is meaningful evidence for bounded app coding through the actual main
orchestrator. It does not establish universal unattended readiness or a 10/10
harness. Crash recovery, startup/status latency, large graph views, broader
workflow gates and the remaining UI/creative/port work stay open in the scorecard.
The next app step is integration of this exact reviewed candidate; do not reauthor
it or repeat the completed trial without a new failure or relevant code change.

The 111 checks took under two minutes. Three routing fixtures accounted for roughly
78 seconds; this is recorded for future test selection, not a reason to weaken the
permission checks. This slice used one source installation and one live orchestration
attempt. No local-model comparison, OpenRouter call or broad regression rerun was added.

Installed manifest:
`952abdfa21ddc245cdba118ecc844fc9dffa21ee6e4603d6c3974ed98fb3c956`.
Routing policy:
`50ebb0302f16089d62752e7c6b1c7d571b7fb6a4ad1655a26a1b231d2089199e`.
Native141/guardian112 remain unchanged. A cold routing-status read exceeded30s before
any mutation; one follow-up and explicit main-session rebind completed. That older
status/startup latency concern remains open. Native acceptance timings do not prove
a startup improvement because the observer starts after launch.

Evidence is under [the QA directory](../../../artifacts/qa/harness-readiness-20260907):
`linux-preflight153.json/.xml`, `legacy-behavior153.json`, `install-preflight153.json`,
`native153-acceptance.json`, `native153-main40-baseline-result.json`,
and `native-main-media-20260910-41-resumed-observed.json`.
Final evidence: [canonical audit](../../../artifacts/qa/harness-readiness-20260907/operation-audit-main41-final.json),
[verified review summary](../../../artifacts/qa/harness-readiness-20260907/main41-verified-review-summary.json),
[complete reviewed diffs](../../../artifacts/qa/harness-readiness-20260907/main41-reviewed-diffs.json),
[final candidate and approval](../../../artifacts/qa/harness-readiness-20260907/main41-final-candidate.json),
and [native result screenshot](../../../artifacts/qa/harness-readiness-20260907/main41-post-delivery-ui.png).
The saved review summary was read before approval, so its review field is null;
the final candidate record establishes the subsequent independent approval.
The [readiness scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md) retains all open issues.

Reusable QA entry points, to avoid creating more per-trial helpers:

- `qualify_bundle.py batchN.json`: freeze declared changes and run selected checks.
- `install_feedback79.py batchN.json`: install/verify that complete qualified bundle.
- `native_bundle_lifecycle.py shutdown|accept --batch N --previous P --policy V`: native lifecycle verification.
- `rebind_native59.py N`: explicit idle main-session policy update.
- `run_saved_candidate_baseline.py --candidate ID --stem NAME`: one baseline app action, no model call.
- `run_native_main_trial.py STEM [--observe-only]`: one dispatch, or reconnect without dispatch.
- `audit_mixed77_workflow.py --operation ID --request ID --name NAME`: verify saved event chains and artifact bytes.
