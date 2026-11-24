# C539: transcript head and projected turns share a bounded snapshot

The shadow auditor's TUI-F04 race is fixed in source. C536's late descriptor read could include a new terminal input that was absent from its projected page. The UI then treated that head as caught up and did not fetch the hidden turn again. This was a deterministic source reproduction, not an observed C538 incident.

## Change

`OrchestratorFabric.transcript` captures the verified stream head first and confines its bounded input, scan and correlation projections to that sequence. Append-only saved events make this a coherent snapshot without a long transaction or blocking lock. A later input or terminal result advances the next activity response, so the existing UI watcher fetches it on its next bounded poll. The head hash covers exactly the declared snapshot.

The sparse newest-input query is bounded before the captured head. Forward scans/cursors also stop there; correlation results appended afterward are deferred rather than represented beyond that head. C536's corrected older-page cursor, overlapping turn spans and duplicate/head UI validation remain intact. This uses the same single descriptor read and existing indexed bounded reads. No UI runtime, permission, routing, tool catalog, API schema or model-budget change was needed.

## Tests and self-audit

Four regressions cover user and typed production inputs, both latest and forward pages, appending a terminal input at the descriptor boundary. They fail on the saved C536 method and pass on the final method. Another case appends a cancellation during correlation projection: the first snapshot excludes it coherently, and the next snapshot includes its matching terminal event/head. The older-page interleaving case remains green.

Seven distinct targeted Python cases and 38 conversation-activity cases pass across the recorded runs. The added native-client case exercises two real activity polls: a page whose captured head precedes a new terminal turn is refreshed on the next poll even when there are no active jobs. No POST, model call or extra activity timer occurs. Ruff is clean. AST comparison limits production changes to `transcript`; unchanged line endings are preserved in all three changed source/test files.

The first run of the new notification fixtures used plain text where a typed notice was required: 5 passed and 2 fixture cases failed. Those fixtures were corrected and all four affected parameter cases passed. A separate pytest process loaded only the exact saved C536 method and confirmed all four final typed regressions fail there. No source app was patched by that control. Unchanged successful checks were not repeated merely for a combined green count.

Evidence: [packet](artifacts/maintenance/creative-transcript-bounded-snapshot-20261006/manifest.json). This checkpoint remains source-only until the next warm source restart. C538's completed video ran on C536 and stays separately recorded; do not attribute its success to this fix.

The receipt guard also found that the preexisting `conversation-activity.test.mjs` had never appeared in the ledger's source-change entries. Its complete pre-edit file is now captured with SHA-256 `2b84437465cb8dcb18700cb1127933ba0813a2a8178c7458a81ac37d3213be6d` as an explicit baseline, rather than claiming a nonexistent predecessor receipt. Other changed files retain their recorded predecessor hashes. The failed guard wrote no ledger receipt.

Continue with the source restart and the existing finished-media loudness tools. No app build or installed activation is required.
