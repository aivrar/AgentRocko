# Harness priorities: results and current remaining work

2026-10-02. Current follow-through to C352, recorded as C353/C354. This report
is the resume point; the authoritative statuses remain in
[the ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json) and
[active roadmap](docs/reports/audits/2026-09-26-four-donor/HARNESS-ACTIVE-ROADMAP.md).

## What progressed

| Priority | Result and evidence boundary |
|---|---|
| Model-owned task sizing | Grok created the assignments and reviewed task list for a small Python checklist CLI. The operator supplied the fixture, frozen verifier, workspace grant and actual route facts, rather than worker steps or a ready-made workflow. This is a bounded task-sizing result, not proof of autonomous project planning at every scale. |
| Capability-aware recovery | Qwen at actual 16K read the files, then exhausted its 4,096 reply tokens. Its largest request used 7,543 prompt tokens: context overflow was not the cause. AR automatically switched to the lead's Grok backup. Grok wrote the CLI and README and ran the frozen verifier once; all five cases passed. Codex Astra independently approved, and completion reached the lead without operator continuation. |
| Reviewed task-list completion | The model-created task list completed. The reviewer proposed no additional tasks. Existing campaign mechanisms are retained; this run does not qualify nonempty proposal admission or a longer evolving campaign. |
| Grounded review quality | Grok and Claude each rejected two planted false claims against the complete generated source and cited the correct lines. The frozen oracle predated these calls. These are supplied-source negative-review probes; Codex's real workflow review also checked the code and saved verifier result. |
| Learning lifecycle | Added an owner-scoped candidate inbox, paged listing, exact inspection and explicit archiving. Capture remains inactive. Retention is capped at 128 per owner and 1,024 globally, with admission before immutable copying. Exact replay still works at capacity. Archive retains evidence and continues to count against the cap; it does not publish, qualify or revoke a skill. |

The visible source UI saved, refreshed, inspected and archived an evidence-linked
proposal. A screenshot exposed an oversized checkbox; it now uses the app's
existing compact layout. The final screenshot shows the archived procedure still
readable and clearly inactive. There is no background candidate polling.

## Verification and self-audit

Forty distinct targeted Python cases and 23 UI cases passed across the affected
files. Pagination, exact replay, quotas, ownership, corrupt legacy records,
archive/restart behavior and model-operation refusal are covered. Contract
validation passes with the complete existing schema set. The 52 available-service
catalog comparisons cover 7,217 real tool definitions and remain identical when
the changed shared management-action list is substituted with its previous value.
No mediated tool definition, permission or approval rule was widened.

The root audit checked the generated code, README, saved test receipt, completion
transcript and both negative reviews against their source evidence. Twelve changed
source/test/generated files are fully recorded. One API source file's original
line endings were restored after testing; normalized text and Python AST are
identical to the tested version. Every unchanged source/test line now retains its
original ending. No extra test run was needed for that mechanical correction.

Operator mistakes are retained: wrong initial API guesses, a collapsed browser
field, helper edit/printing/export assumptions, and incomplete contract-generation
input. The first direct review probes also used the wrong portable HOME. Using
the proven `/worker/home` profile made both Grok and Claude succeed without
credential copying or another sign-in. These setup failures are not model-quality
or account failures.

The owned Qwen instance was unloaded. The source server and AR Playwright browser
stopped cleanly, with zero active leases, process bindings or browser workers.
Omni and the user's other workload were left untouched. No app/native build,
installation, activation, new dependency or model download occurred.

## Correct remaining work, in useful order

1. **Longer live campaign:** use a representative task that produces genuine
   reviewer proposals; observe the lead accept or decline each, add the required
   work, obtain fresh review and finish without rerunning accepted workers.
   Do not force a suggestion or count an ordinary repair round as this proof.
2. **Local task fit:** qualify smaller useful assignments with the local model
   before giving it broader coding work. The successful fallback establishes
   containment; it does not make Qwen's failed 4K assignment a success. Avoid
   another blind increase in reasoning, context or deadline.
3. **Useful learning, B12-04:** select a real recurring task family and declare
   quality/cost/latency gates. The existing 20-pair held-out floor, failure replay,
   canary and independent publication review still apply. This captured general
   procedure is only a proposal, not demonstrated improvement.
4. **Safe candidate storage reclamation:** archival deliberately retains evidence.
   A reference-safe purge would be needed to reclaim space and reuse a full quota;
   no deletion of learning/replay evidence is being assumed safe.
5. **Separate delivery qualifications:** managed-local first-primary onboarding,
   fresh-machine account startup, installed/native shell and other operating
   systems remain open. They do not require more harness architecture or block
   source work, and delivery still needs permission.
6. **Competitive proof:** compare equivalent task outcomes with recorded revisions,
   routes and budgets before claiming superiority. GitHub popularity is not a
   harness correctness score.

The current mechanism work is useful and bounded. There is no known new source
defect left from this pass. Longer-task and learning qualifications remain honest
gaps; this report does not convert them into a universal 10/10 claim.

## Exact references for the next assistant or auditor

- [Plan and evidence packet](artifacts/maintenance/harness-autonomy-priorities-20261002/PLAN.md)
- [Machine-readable results](artifacts/maintenance/harness-autonomy-priorities-20261002/RESULTS.json)
- [Source files, preimages and fingerprints](artifacts/maintenance/harness-autonomy-priorities-20261002/source-changes.json)
- [Final self-audit](artifacts/maintenance/harness-autonomy-priorities-20261002/final-self-audit.json)
- [Verified saved coding events](artifacts/maintenance/harness-autonomy-priorities-20261002/saved-coding-events.json)
- [Saved call metrics](artifacts/maintenance/harness-autonomy-priorities-20261002/saved-coding-call-metrics.json)
- [Exact verifier receipt](artifacts/maintenance/harness-autonomy-priorities-20261002/coding-verifier-saved-result.json)
- [Reviewer probes](artifacts/maintenance/harness-autonomy-priorities-20261002/review-correct-profiles/)
- [Final UI screenshot](artifacts/maintenance/harness-autonomy-priorities-20261002/operator-ui/candidate-compact-final.png)
- [Clean shutdown](artifacts/maintenance/harness-autonomy-priorities-20261002/source-final-shutdown.json)
- [Research entry point](side_auditor/START_HERE.md)

Read current ledger/roadmap first, preserve sealed evidence, and do not rerun the
one-time edit/recording scripts. Continue direct harness work with focused tests
and self-audits. No speculative framework, repeated green experiment or unapproved
app build. Independent Claude audit remains appropriate after substantial
accumulated changes rather than after each small step.
