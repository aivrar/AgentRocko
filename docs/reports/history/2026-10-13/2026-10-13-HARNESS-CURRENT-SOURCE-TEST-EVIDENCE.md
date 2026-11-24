# C1078: distinguish current-source tests from historical results

C1077's independent reviewer caught a test worker claiming a nonexistent fresh run after a repair. The run eventually completed autonomously, but the extra review and continuation were costly. C140 also identified the general distinction between replaying an old execution receipt and testing current files.

The existing workspace `changes` read now returns `test_evidence`: the digest and byte count of its current owned-copy scan, the number of retained matching receipts, and at most eight newest matching run IDs, states, return codes and record hashes. It reuses the scan already required for the change review. Receipt traversal is bounded to the existing 128-run retention limit and streamed; only displayed matches receive record hashing. Failed tests can match current source, so matching is explicitly not an approval or proof of adequate tests.

Saved test results, including same-ID replays, now explicitly say their source freshness was not checked. They remain historical and retain their exact record hashes. No old result is rewritten, no same-ID invocation reruns, no grant is renewed, and no attempt is consumed by a read. A new execution still requires the existing permission and budget.

The workflow-creation example now tells the lead to select evidence for repaired source, inspect the matching command/result, and use a fresh run ID only when needed within the existing grant. It also clarifies C140's scheduling point: do not serialize independent editors merely to fold testing into one of them. The note stays within the existing 1,024-byte limit; no limit was raised.

## Verification and limits

74 distinct focused cases pass on their final affected code: 40 existing workspace execution, receipt, output, contention, batch and admission cases; four freshness cases; and 30 API/example cases. The four new cases exercise run/edit/replay/new-run behavior, one-scan evidence, bounded newest matches with full counts, same-copy access, failed/legacy/interrupted/modified receipts and cancellation. The API package regenerates exactly. No new UI code, model call, build, install or activation was needed for this source qualification.

The first test iteration had fixture errors (missing internal admission identity, TEXT instead of BLOB rows, and immutable API projections treated as ordinary JSON). These were corrected without changing production permissions. The first example draft exceeded the existing byte cap and was shortened; the failed generation/tests are retained. The source originally mixed line endings; unchanged lines and those existing mixed endings remain exact. These intermediate failures are not counted as product regressions or additional passing cases.

Only two existing functions changed in `workspace_commands.py`: `compare_changes` and `_row_result`; one private projector was added. `run_command`, admission, permissions, sandbox execution, tool definitions, routing policy and stored receipt format are unchanged. The other edits are one example note and its two generated API projections, plus the new test file. The UI's existing execution-details view accepts and displays additive metadata.

Freshness describes the scan under AR's copy lease, including file modes. It does not promise future files remain unchanged, qualify an untested dependency outside the copy, or prove a matching suite is adequate. The model can still ignore evidence or invent prose; independent review remains in place. No reduction in live latency or hallucination rate is claimed. This closes the source-evidence ambiguity; it is not a universal autonomy score increase.

Evidence: `artifacts/maintenance/harness-workspace-test-freshness-20261013/`, including originals, changes, self-audit and all test iterations. Next qualification should be a small read-only check of current versus historical results, not another long coding run.
