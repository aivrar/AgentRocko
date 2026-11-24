# First real AR app build: Media Library page filters

Status: the bounded app trial is blocked; no app candidate is installed.
Direct harness corrections354 are installed and accepted.
Current baseline: source354 / native197 / guardian171 / routing2.30.0, discovery22.
This is the user's approved first non-harness app task following the
[self-build entry audit](2026-09-14-HARNESS-SELF-BUILD-ENTRY-AUDIT.md).

## Task and ownership

AR's main orchestrator created an author, validator and independent reviewer.
Codex CLI filled the author/validator roles; Grok4.6 xhigh filled independent review.
The task adds Clear page filters to Media Library and shortens adjacent wording.
Clearing must preserve organization filters, page, layout, selected artifact and
batch selection; use one local redraw, useful keyboard focus and no network or
persistence effects. Scope is the existing app function, its small state helper
and one regression file. Codex observes, checks the native UI and handles installation;
AR writes the application code. Harness repairs remain Codex's responsibility.

## Actual outcome so far

- Original workflow: native-media-filter-recovery-20260914-350.
- Candidate1: candidate-plan-5462e3cf5162d90ce557217e9f60f84d. Qualification caught
  a test VM redeclaring const toolbar on its second render. Grok rejected the
  candidate. AR automatically dispatched the allowed repair and dependent checks.
- Candidate2: candidate-plan-64e4fdc1665b8c7b7668253f1dda7e8f. AR wrapped each VM
  render in a function scope.91 candidate tests and6 host checks pass, and all
  three host qualification checks are accepted. Codex did not edit the candidate.
- Grok's final review exceeded300 seconds after reading broad app.js pages and
  passing logs despite complete diffs. One log request contained a mistyped hash.
  Host pagination was correct. The original workflow blocked and delivered its
  result at1174.995 seconds; all resource counts returned to zero. It was not
  an unattended success and did not modify the installed app.
- Recovery: native-media-saved-review-20260914-350. A fresh Codex evidence worker
  and independent reviewer inspect the exact saved candidate; no authoring,
  qualification replay, new candidate or deadline increase is authorized.
  The reviewer read the summary and three complete diffs and saved approval.
  The recovery workflow then blocked because the evidence worker's descriptive
  result did not match the strict combined-role candidate handoff. Candidate
  approval remains valid; workflow acceptance was not recorded. Recovery ended
  at196.040 seconds, with all resources clear.
- Native preview found a fifth direct child in a four-column toolbar, leaving
  Refresh oversized on its own row. No installation occurred. Query/family/both
  clearing passed the native one-redraw/no-request/focus/state checks after the
  tester correctly waited for preceding selection reads and focus restoration.
  Early QA selector and unsettled-observer failures are retained separately;
  they are not claimed as application defects.
- Layout repair: native-media-layout-repair-20260914-350, one new candidate,
  Codex author/validator/reviewer, same three app paths, no CSS/dependencies.
  Main saved the roles and plan, then failed with ValueError before run intent.
  Codex confirmed one exact native Run identity to start the saved plan. This is
  assisted recovery, not automatic success. The354 follow-up below subsequently
  diagnosed A352-01 from the separate harness log and fixed stream-stop handling.
  Candidate3, candidate-plan-5a7533e9530aacbf5982eb1186e53836, preserves the exact
  test/helper bytes and groups the two action buttons. All91 candidate/6 host
  tests pass. The independent reviewer rejected approval because it lacked a
  disclosed reader for unchanged app.css, which the assignment required it to
  inspect. This is an evidence-access blocker, not an observed code defect.
  The workflow ended blocked at1077.616 seconds from initial chat dispatch,
  including the delay before manual run confirmation. No additional candidate
  or qualification replay follows this bounded trial. All resources are clear.

The final candidate did not reach native visual acceptance. The earlier preview
did exercise local filtering and expose the layout problem. None of the three
app candidates is deployed. Do not count a passing test suite or a saved candidate
approval as accepted end-to-end app delivery.

## Direct harness corrections

The real recovery exposed a mismatch between combined-role instructions and
349's strict approval gate. Qualified351 makes the response format explicit in
the role and saved-review coordinator guidance, and validates that handoff before
dependent review. No ID extraction from prose, guessed evidence or weaker H4
approval is introduced. Routing2.29.1 retains discovery21 and the same tools.
The first350 qualification caught a missed explicit discovery-version mapping;
351 corrects it.16 focused checks pass, including real combined H1/H2/H4 coding,
saved-review permission boundaries, early invalid-handoff rejection, exact
approval and candidate transaction/event guards. No live-provider sweep.

## Evidence

All receipts are under artifacts/qa/harness-readiness-20260907:

- native350-media-before.json/png and native350-process-opened.json/png:
  native app inspection and workflow observation.
- native-media-filter-recovery-20260914-350-config/issued/observed.json:
  exact task, wire authorization, rounds and delivered blocked outcome.
- operation-audit-native-media350.json:351 events and124 artifacts verified once
  after the original workflow became idle. native350-analysis.json retains tool
  calls and model latency for diagnosis; this audit is not rerun for recovery.
- candidate350-export-r1.json and candidate350-review-r1.diff: exact sealed
  candidate and unchanged qualification evidence. Export occurred while its
  independent review was pending; final journal state is checked at admission.
- operation-audit-native-media350-recovery.json:115 events/38 artifacts; saved
  independent approval followed by the combined handoff mismatch.
- operation-audit-media350-layout-dispatch.json:26 events/8 artifacts; prepared
  plan and failed main dispatch. Native Run confirmation is retained separately.
- candidate350-export-layout.json and candidate350-review-layout.diff: candidate3.
  operation-audit-native-media350-layout.json verifies202 events/75 artifacts for
  its author/qualification/review/completion, without repeating the dispatch audit.
- linux-preflight350/351: initial discovery-mapping integration failure and the
  corrected16-check passing harness bundle. Prepared batch352/admission/UI scripts
  are unexecuted plans for app admission, not acceptance receipts.

APP350-01, APP350-03 and A350-04 are tracked in the
[readiness scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md).
A350-02 is a separately discovered manual-client patch contract mismatch;
it does not affect this delegated author path. Broader TQ reconciliation and
automatic portable installation/rollback/resume remain open. This one app task
does not establish complete donor parity or universal unattended reliability.

## Source351 checkpoint (historical)

Source351 contains only Codex's direct harness corrections; all Media candidates
remain isolated. Installation verified1,180 source files and35 native files.
Native Ready was observed at75.535s after this operational
launch (not a controlled cold measurement), with empty Chat, no captured page
errors and four zero resource counts. No app admission receipt exists.

The trial demonstrated real authoring, automatic repair, saved-review recovery
and fail-closed approval. It did not demonstrate efficient unattended delivery.
The timings include1174.995s original workflow,196.040s saved-review recovery and
1077.616s layout attempt; the last includes a substantial tester diagnostic delay
before confirming the prepared plan's Run action. Do not attribute all elapsed
time to model inference. QA selector/focus-settling mistakes also consumed time.
Repeating this whole sequence would be wasteful. The next narrow work should
resolve A352-01/02/03 with direct harness changes, then resume the same app task.
The missing CSS evidence calls for improved review access, not rewriting working
app code or widening the task into the other creative libraries.

## Direct harness follow-up: source354

The user approved the three recommended direct harness fixes. A352-01/02/03 are
closed in installed354. AR's Media application files remain isolated and unchanged.

The full traceback was retained in /var/log/agent-rocko/harness/operations.jsonl,
separate from the top-level application log. It locates the pre-dispatch ValueError
in ApplicationServiceRegistry.bounded_emit: a stopped stream was followed by another
progress event, producing a sequence error. The original stream stop trigger is not
conclusively known; native QA reloaded the UI during this period. The existing
first-party transport cancels disconnected requests.354 now retains that stop and
propagates cancellation from chat progress before another effect. It preserves
strict sequencing while connected and does not retry any saved tool or model call.

review_file now serves unchanged supporting files from the verified sealed tree
using side=after. Path, manifest, regular-file, byte and hash checks are reused.
Changed-file before reads still require their original source hash; diff and exact
approval rules are unchanged. Discovery22 advertises the extra context without
changing legacy descriptions. Native354 successfully read4096 characters of the
previously unavailable app.css from candidate3 with its exact original SHA-256.
Reading evidence does not change that candidate's rejected verdict.

Review findings are now classified before the repair-budget check. Harness and
authorization blockers keep their proper reason at zero budget; repairable findings
still exhaust the configured limit. Historical workflow records remain intact.

54 focused tests pass in50.75s.353 first passed all three composed stream tests,
then stopped on a new QA callback that returned None instead of boolean false;
354 fixes that test-only callback. The same affected suite then passes. This is
not another product defect or provider trial. Installed source verification covers
1,180 source files and35 native files in31.160s. Native acceptance observed Ready
at69.536s after operational launch
(not a controlled cold-start measurement), empty draft, no captured page errors
and all four resource counts zero. Native saved CSS evidence read also finishes
with zero resources. No paid/local model calls or qualification reruns were made.

Receipts: dispatch353-harness-diagnostics.json, linux-preflight353/354,
install-preflight354.json, native354-acceptance.json, native354-chat.png and
native354-review-context.json under the existing QA directory.352 remains unused.

Next: reuse AR's exact saved application patch in one fresh candidate against354,
qualify and independently review it, then finish native functional and wide/narrow
visual acceptance. The old rejected candidate supports only exact review replay;
its verdict cannot be overwritten. A fresh candidate is therefore required by the
current integrity contract, not permission to restart broad authoring or tests.
The app task and broader readiness scorecard remain open; no10/10 claim is added.

## Mixed-provider delivery installed in source356

The original Media page-filter task is now installed. The fresh356 candidate
contains the exact AR-authored three-file layout patch retained from350. Qwen3.8
27B at16K qualified it successfully (91 candidate/6 host checks). Grok xhigh timed
out during independent review; a bounded Codex saved-review recovery357 approved
the same candidate, without rebuilding or repeating passing qualification.

Codex native acceptance checked clear behavior, keyboard focus, preserved local
and organization selections, one redraw/no artifact requests, and1600/1000px
toolbar layouts. It then admitted only those exact reviewed bytes and combined
them with direct355's llama.cpp context-budget fix in installed356. The full
browser QA selector now uses Search this page. Qwen residency is released and
all four resource counters are zero. Source verification covers1,181 files and
35 native files. Screenshots and receipts use native356 under the existing QA root.

APP350-01/06 are closed. A350-04 reviewer efficiency remains open: Grok spent much
of its review reading CSS pages to locate selectors. A355-06 records the missing
bounded candidate search. The tester set up teams, chose provider fallbacks and
installed the update; this was assisted app delivery. See the
[local runtime/context audit](../runtime/2026-09-14-LOCAL-MODEL-RUNTIME-AND-CONTEXT-AUDIT.md)
for exact Qwen/Grok results, runtime port gaps and next steps. No10/10 claim.
