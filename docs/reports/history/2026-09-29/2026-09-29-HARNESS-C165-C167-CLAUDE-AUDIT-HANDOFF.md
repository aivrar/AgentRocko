# C165-C167: combined harness audit handoff

The user asked for three items: finish the saved independent review, improve Qwen's
reply budgeting within context, and test eligible recovery without repeating finished
work. Both bounded live workflows accepted; one recovery code defect was found/fixed.

[Source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md) owns status; B09-03 remains
the broader residual owner. [Complete batch results and limits](artifacts/maintenance/harness-budget-recovery-20260929/RESULTS.md).

## Production change to audit

`src/agent_rocko/workflow_failure_recovery.py` previously expected a nested invocation
in terminal mediated-tool events. Those events instead carry the invocation hash and
prepared-event reference, so completed reads looked unsettled and safe recovery stopped.
The reader now matches that reference plus exact scope/fingerprints/lease/fence.
Only settled read-only effects qualify; uncertain outcomes and writes still block.

Tests: added `tests/foundation/test_workflow_settled_read_recovery.py` using real tool
receipts; adjusted `test_workflow_failure_recovery.py` to remove a stale policy-version
assertion and strengthen unsafe-replay fixture scope/reason checks. 61 distinct cases
pass, including the five strengthened cases rerun after their final adjustment.
Positive read cases fail on original source. No full suite was run.

Review receipt matching and scope isolation, successful versus failed read handling,
unknown/unfinished effects, and unchanged opt-in permission/recovery bounds. Source
and existing test remain LF; new test LF; pyproject unchanged. No new lint findings;
17 old formatting findings remain. See [diff](artifacts/maintenance/harness-budget-recovery-20260929/source.diff),
[identities/original paths](artifacts/maintenance/harness-budget-recovery-20260929/source-identities.json),
[old-source regression](artifacts/maintenance/harness-budget-recovery-20260929/settled-read-regression.txt),
[61-test run](artifacts/maintenance/harness-budget-recovery-20260929/recovery-after.txt),
[final unsafe-replay cases](artifacts/maintenance/harness-budget-recovery-20260929/unsafe-replay-final.txt).

## Live evidence

- **Saved review/recovery:** operator-prepared read-only Grok inspection, one controlled
  primary reviewer `transport_error`, explicit eligible Sol backup. AR recovered
  automatically; independent approval followed. Finished inspection ran once; original
  14-test receipt and final code unchanged; zero edits/test executions. This was fault
  injection before tools, not a real Astra/provider outage. It ran before the receipt
  fix, so live recovery after a read is not claimed; real-read receipts are exercised
  in focused source tests.
- **Qwen budget:** fresh bounded batching implementation with explicit7168 reply reserve
  in16K. Real Sol planning, one Qwen write, one six-test run (all pass), independent
  Grok approval and automatic owner notification. Eight Qwen calls, conservative
  maximum16371 tokens; earlier evidence paged. Maximum actual completion2365 means this
  qualifies reserve handling, not a causal cure for the previous4096 exhaustion.
  Existing explicit-budget API/behavior was sufficient; no automatic cap widening or
  global default change was needed.

[Saved review proof](artifacts/maintenance/harness-budget-recovery-20260929/review165/acceptance-verification.json),
[independent verdict](artifacts/maintenance/harness-budget-recovery-20260929/review165/review-saved.txt),
[Qwen final source/test proof](artifacts/maintenance/harness-budget-recovery-20260929/budget166/acceptance-verification.json).
Each attempt folder also has raw canonical events, verified tool results, result and
observation JSON. `review165` observation has prior history: use current-run timestamps
and its acceptance verification for new effects. Artifact names are not receipt IDs:
C165=review165; C166=source recovery fix; C167=budget166.

## Boundaries and handoff rules

No app build, installation, activation, UI change or model download. No AR self-edit
of its harness. Qualification writes only occurred in the isolated batching fixture.
Owned models, threads, credentials and leases cleared; AR WSL stopped, user Omni
preserved. [Cleanup](artifacts/maintenance/harness-budget-recovery-20260929/cleanup-verification.json),
[final state](artifacts/maintenance/harness-budget-recovery-20260929/final-state.json),
[evidence manifest](artifacts/maintenance/harness-budget-recovery-20260929/evidence-manifest.json).

Prior poll usage was exported during necessary WSL use:172337 reported tokens for
seven poll-producing calls, mostly repeated context. This is not a billing claim.
[Exact usage](artifacts/maintenance/harness-budget-recovery-20260929/previous-poll-usage.json).
No further wording or polling controls were added. Unknown CLI diagnostic messages
and autonomous route/budget choices remain separate follow-ups.

Keep this one coherent audit. Preserve unrelated dirty work and line endings; do not
repeat live tasks or broad tests solely to audit saved evidence. Inspect a targeted
case if a real gap appears. Installation/backup expansion stays parked. No builds or
deployments without user permission. All initial fixture/test setup failures are
identified in RESULTS; they are not counted as product defects or passing tests.
