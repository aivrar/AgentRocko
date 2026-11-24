# C1147: keep failed-test evidence usable during repair

New API-route runs can prioritize the exact most recently observed failed test result after it falls behind the latest two tool groups. The retained window includes the original command, result, receipt, log tail, source identity and every intervening call/result. It fits within the existing request budget and reply minimum; if it cannot fit, the existing file/read and archive fallbacks remain.

This is saved reply-budget policy 6. Policies 1–5 replay unchanged. The context projection version, native CLI path, tool catalogs, authority checks, permissions, deadlines and resource limits did not change. A later completed passing check suppresses this preference. Recent checks already covered by the two-group candidate do not trigger another allocation. The evidence remains historical; a later edit is not relabeled as covered by that test.

## Why this change

Shadow C180 distinguished retained failure identities from missing error text in C1141 turns 11–12. Offline inspection confirmed the distinction. The newer recent-file pair can still omit a failed check before those reads. The latest C1146 run already kept its error text during the successful repair; this change is not credited with that success or its timing.

The bounded regression drives the real runner at 16K: a failed check, two file reads and a response. Previous policy 5 loses the full error text; policy 6 retains the exact failed result and both files when they fit. The same case works without a large unrelated earlier file. Oversized evidence falls back, a later pass supersedes the preference, and restart reuses the saved request without executing anything twice.

## Verification and self-audit

- **46 tests pass on the final source**, including six new regression cases and the related context suites. The prior successful draft run is not added to that count.
- **68 saved projections reproduce exactly.** This replay preceded the last change inside the new matcher; a final AST comparison proves all pre-existing rollover code remained identical. The final matcher was separately checked against real saved receipts.
- Five real failed-result windows are recognized from C1141/C1146. Their original command/log/receipt rows are preserved byte-for-byte. The nine captured C1146 rollover decisions would keep their saved reply allocations: recent failures were already visible, the older failure window is too large, or a passing result supersedes it.
- C1141's original complete request envelopes are unavailable. Candidate sizes of 34,811 and 42,872 bytes at turns 11/12 do **not** establish they fit the original reply-floor budget. There is no claim this change alone would have made that earlier model run succeed.
- Unchanged source lines retain their exact bytes and line endings. No generated API or catalog files changed. The final diff was reviewed for policy gating, unchanged old paths and exact history ordering.

Self-review caught a real draft problem before delivery: the new fixture said `state: completed` for a failed check, while actual receipts say `state: failed` and `outcome: completed`. The matcher initially ignored those real failures. Both were corrected, and the final tests plus saved-data probe cover the actual shape. The existing unknown-version test now rejects 7 instead of the newly valid 6. A guarded editing script stopped an overbroad replacement before it could alter the unrelated feedback-version check. Test-helper and read-only probe mistakes are recorded in `final-self-audit.json`; none affected a live run.

## Limits and next work

No model, app, browser, build, installation or live database was used for this slice. The new preference may trade older optional file history for actionable error details; it preserves the complete latest two groups and never starves the reply. Very large failure histories still require explicit recall. This is bounded context reliability, not a demonstrated speed improvement or a rating increase.

Continue with the measured planning/schema-discovery and completion overhead. Verify which schemas the lead actually saw before treating a lookup as waste. C1146 remains the latest UI qualification: 19 frozen checks passed with independent approval and automatic delivery in 419.89 seconds. Its task-loop assessment is 8.5/10; efficiency remains 6.5/10 and useful learning 6/10. No claim of universal 10/10 or competitive ranking is made.

Packet: `artifacts/maintenance/harness-failure-detail-20261014/manifest.json`. Key evidence: `qualified-tests.json`, `qualified-tests.txt`, `final-replay.json`, `production-candidate-check-final.json`, `final-self-audit.json`, and recorded source originals/final diff. `apply_source.py` is the initial guarded edit helper; subsequent reviewed corrections are represented by the final diff, not by rerunning that helper.
