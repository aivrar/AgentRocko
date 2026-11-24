# Staged coding qualification and governance controls — source212

Source212 is installed and accepted in the native Agent Rocko app. Native197,
guardian171 and routing2.14.0 remain current. All production harness changes were
authored directly by Codex. AR ran only a new, isolated coding qualification
fixture; it did not implement its own harness or resume the rejected subtitle work.

## Staged coding trial64: passed within the bounded scope

Workflow `native-harness-staged-fixture-20260913-64` completed in 426.291s,
including main dispatch, candidate authoring, validation, independent review and
owned completion delivery. One UI submission, no external steering or replay.
Codex authored the candidate, Grok4.6 with the configured xhigh reasoning route
validated it, and a separate Codex reviewer inspected both complete diffs and the
saved qualification before approving both workers. Grok made two completed model
calls totaling 74.768s; this is evidence for its bounded
validator role, not a general reasoning-model reliability claim. Codex's recorded
model identity was `configured-default`, so no exact Codex model is inferred.

Candidate `candidate-plan-034f8064646a55fb61249ebe74448177` added only the interval-merging fixture and
its executable unittest module under `src/agent_rocko/self_build_tests` in the
unpromoted candidate. Direct review found ordinary bounded validation, sorting
and merging code, explicit Boolean rejection, input preservation and tests for
the required boundaries and rejected input categories. All three qualification
checks passed: 108 candidate tests and six host tests, no failures/errors/skips.
The shared source has neither fixture file; no promotion occurred.

The saved workflow is accepted, completion is delivered, and active work,
activities, processes and cleanup-required counts are all zero. The read-only
audit verified 163 events and 52 referenced artifacts; its database snapshot took
1.958ms. Both returned candidate-ID artifacts were identical, and the independent
review correctly deduplicated their shared evidence hash while reviewing both workers.

This passed on the first candidate. No repair was necessary or manufactured.
Live author→reviewer-finding→repair→revalidation remains unqualified by this trial.
There was no baseline run because these are new fixture files with no preceding
implementation, and no historical regression claim is made.

## Governance UI: installed and native-verified

GOVERN-CATALOG-DEPTH-212 is closed. The previous view put 58 capability cards and
six domain cards above useful self-awareness controls. Existing lists now start
inside standard collapsed details/summary controls, preserving all contents.
The normal native app check expanded and closed both lists, verified all
58 capabilities and 6 domains,
and captured screenshots. No custom animation or state machinery was introduced.

Twelve affected UI tests passed in5.252s, with no added threads. Installation
took 23.668s and exact installed source checks passed. Native
acceptance passed in 167.490s total, Ready after
118.231s, with zero page errors. This restart was part of
installation, not a controlled cold-start benchmark. No additional model trial
or donor verification was run for this UI-only change. Chat is restored and idle.

Source211's routine self-model/donor-verification separation remains installed:
ordinary reports do not trigger source verification; the explicit button retains
full integrity checks and inline pending/verified/failure feedback. Its existing
35 backend and19 UI checks and native button proof were reused.

## Remaining gaps and evidence limits

- The general startup/storage latency issue remains open despite the fast ordinary
  self-model path. Do not equate a single operational timing with a distribution.
- DELIVERY-FEEDBACK-63 and exact assignment-history access recurred: the main
  completion said assignment text was unavailable through incomplete history and
  described delivery as currently delivering. The durable final state is delivered.
  Neither sentence establishes lost assignments or failed delivery; exact access
  and status reporting still need correction.
  Saved tool receipts identify both causes more precisely: execution-history
  coverage explicitly excludes operation plans, and the operation read exposes
  work metadata and output pages without the exact saved assignment prompt. The
  plan itself is retained and hash-checked by `_operation_plan`. Add a bounded,
  owner-authorized assignment read instead of relaxing history exclusions or
  repeatedly refreshing the archive. The delivery read occurred inside its own
  completion turn, when `delivering` was accurate; the model copied this transient
  state into durable final prose. Fix snapshot interpretation and live feedback
  without prematurely marking delivery complete or rewriting historical messages.
- General reviewer role fit, live repair-cycle proof, remaining interruption and
  provider evidence, full graph-export size, and the original unexplained
  interpreter crash remain open as previously recorded.
- The first Process UI observer assumed the trial would appear on page1. Existing
  pagination exposed it on page6 and the native screenshot showed the accepted
  workflow while main completion was still running. This was a QA navigation
  assumption, not evidence of a workflow failure. No rerun was issued.

Engineering assessment remains8/10 capability and7/10 dependable unattended use;
these are judgments, not completion percentages. This slice closes one bounded
staged-coding qualification and the catalog-depth UI issue. It does not establish
10/10 harness readiness, full TQ parity or completion of the four distro ports.
Broader app/creative construction remains deferred.

Evidence directory: `artifacts/qa/harness-readiness-20260907/`.
Primary receipts: `native64-qualified-summary.json`,
`operation-audit-native-staged64.json`, `native64-analysis.json`,
`native-harness-staged-fixture-20260913-64-observed.json`,
`linux-preflight212.json`, `install-preflight212.json`,
`native212-acceptance.json`. Native images: `native211-fixture64-process-opened.png`,
`native212-govern-collapsed.png`, `native212-capabilities-expanded.png`,
`native212-domains-expanded.png`, `native212-chat.png`.
