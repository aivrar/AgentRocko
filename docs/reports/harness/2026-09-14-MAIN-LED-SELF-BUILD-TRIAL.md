# Main-led self-build trial

The main orchestrator successfully created its own team and visible task list,
but this trial did not complete a self-build. It exposed two concrete harness
issues now corrected in source378. Native restart acceptance passed: Ready74.119s,
total94.349s, no page errors and all four resource counts zero.

## What AR controlled

The request asked for concise Media Library help, preserving per-user organization,
shared selection and page-only search. AR received requirements, permitted source
roots and the available model pool. The external tester supplied no app patch,
child IDs, assignments or workflow definition.

Grok4.6 xhigh created a Codex author, a local LM Studio Qwen27B qualifier at16K,
and an independent Grok reviewer. It saved a three-stage plan with the requested
task list, two-candidate allowance and one repair round. The plan's roles and
dependencies were sensible; a small task did not need more workers.

## What stopped it

1. **Planning latency:** three Grok exchanges consumed about274s. The300s main
   request limit expired after saving the plan but before dispatch. Prompts grew
   from30,038 to45,676 tokens. No worker had started.
2. **Recovery guidance:** a fresh request could read the original plan but its
   coordination run call correctly lacked authority over a different task. The
   error requested approval without naming the existing effect-tool route. Grok
   changed run IDs and explored tools until its second300s limit. No run occurred.
3. **CLI call identity:** after explicit native UI dispatch, Codex made three
   invalid regex searches, then corrected them to literals. It reused response-local
   call labels in its second exchange, which AR treated as a run-wide collision.
   AR stopped before executing the corrected calls. No candidate existed.
4. **Completion:** Grok inspected the failed work and archives, then also reused
   a prior call label. Its completion turn failed without a saved final summary.
   A native status observer separately hit the recurring session-open timeout;
   a later read recovered terminal status without replay.

The literal-search correction is retained in the actual response artifact. Donor
searches were attempted but rejected before reading donor content. This is not
evidence of a completed donor-source inspection or port.

## Direct harness changes

- The cross-task error names `application.orchestrators.manage` and the exact
  payload/approval path, says to preserve IDs, and confirms no action occurred.
  A composed regression verifies denial before approval, successful dispatch after
  exact approval, and preservation of the original plan, task root and expiry.
  No new permission, retry loop, tool or enlarged budget was added.
- The CLI adapter scopes valid response-local labels to the provider request.
  Identical request/label pairs remain deterministic; duplicates in one response
  remain invalid. Both Codex and Grok pass the adapter regressions. Raw response
  hashes and the existing mediated replay guards remain unchanged.

Qualification376 passed127 affected checks. Qualification378 passed58 affected
CLI checks. Qualification377's first two adapter checks passed before a new test
fixture omitted a required schema field;378 fixed that fixture and completed the
interrupted checks. Passing workflow suites were not repeated.

Source378 is installed over375, with1,184 source files and35 native files verified.
No app patch was authored or installed in this trial. The exact owned Qwen instance
is released and all four resource/cleanup counts were zero before shutdown.

## Assessment and next acceptance

This is a partial autonomy result: team creation and planning worked; uninterrupted
dispatch, source inspection, qualified app output and dependable final reporting
did not. The external tester clicked Run on AR's saved plan after two failed main
requests. Do not count that as autonomous dispatch or rebuild the failed operation.

The next useful acceptance is one fresh bounded app workflow on378, retaining
AR's planning responsibility and exact saved failure evidence. Reuse the passed
qualifications above. Grok planning/completion latency and provider-role fit remain
open; the CLI identity fix has fixture coverage but needs the next live operation.
The native session-open timeout remains unexplained. Overall ratings remain8/10
capability and7/10 dependable unattended operation; no four-distro completion claim.

## Evidence

All receipts are in `artifacts/qa/harness-readiness-20260907`:

- Main request: `native-main-media-autonomy-20260914-376-observed.json`;
  audit37 events/11 artifacts in `operation-audit-autonomy376.json`.
- Recovery request: corresponding`376b-observed.json`;
  audit53 events/15 artifacts in `operation-audit-autonomy376b.json`.
- Explicit UI run: `native-media-plan-dispatch-20260914-376c-observed.json`;
  author audit28 events/7 artifacts in `operation-audit-native-media376.json`;
  completion audit72 events/27 artifacts in `operation-audit-media376-owner.json`.
- `media376-operation-current.json`, `media376-final-status.png`,
  `lm376-released.json`, `linux-preflight376.json`, `linux-preflight378.json`,
  `install-preflight378.json`, `native378-acceptance.json`, `native378-chat.png`.

Live issues are recorded under A376 in
[the readiness scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md).
