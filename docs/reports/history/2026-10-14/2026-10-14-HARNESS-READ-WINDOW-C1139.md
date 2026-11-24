# C1139: retain a fitting workspace read window

New API tool runs can allocate enough input room for the contiguous window through their latest successful typed workspace-file reads. This addresses the reproduced case where four small files fit the16K route but only the last two remain visible. It does not guarantee local-model completion or solve every saved C1137 reread.

## Change and safeguards

Two production files changed: mediated_context_rollover.py sizes the window; mediated_model_tools.py selects it under new saved fresh_result_reply_budget4. Identity includes exact call arguments, workspace copy, path, start line and full/partial mode. This selects a boundary in original history; it never merges or deduplicates source content, edits hashes, stitches pages, or replaces versions. Every intervening tool call/result and effect/test receipt is retained intact.

The whole window must fit beside the existing2048-token reply floor (or smaller caller ceiling), using the real route's required-schema/envelope calculation. Otherwise the existing two-group, one-group and partial-result rules apply. No caller ceiling, context length, time, tool count, grant, approval or retry is increased. Native CLI allocation is unchanged. Existing saved policies1..3 retain their branches; context version32 and tool catalogs are unchanged. The current policy version is saved before calls, including on restart.

## Evidence

- New real-runner regression: before change2failed/2passed; both failures lose the first two of four files. Initial fix4passed. The final focused run has45passing cases, including all8 new tests. Do not add overlapping totals.
- Final tests cover full HTTP request/context bounds at16K, reply ceiling/floor, exact four-file visibility, oversized-window fallback, same-copy content changes, different copies/pages, intervening test receipts, and crash/resume without tool/model reexecution. Existing fresh/partial/archive/receipt tests included.
-47 archived projections across four prior packets reproduce their exact saved hashes on final code. All old data and projection semantics stay unchanged.
- An earlier prototype prioritized distinct file bodies inside the original budget. It did NOT fix C1137's closing cycle and is not production code. The actual new implementation changes allocation only when the full read window fits.
- C1137 source-only sizing: closing turns10/11/12 require33,736/34,345/35,499 bytes versus observed28,538/28,721/31,672. Earlier windows are too large. This is exact message-window sizing, not full original route/catalog-envelope reconstruction, a live behavioral result or proof all those windows fit at the floor.

Self-audit: exact originals, line endings, old reconstruction, policy gates, fallback and effect evidence checked. New test-output records follow final code. No build, model call, app launch, schema/API regeneration, routing-policy change or permission widening.

## Remaining work

C1137 already recovered autonomously, but it took672.206s. No rating lift from synthetic cases alone. The final answer-only path still budgets tool schemas that it subsequently removes; inspect that separately next. Local memory headroom must satisfy unchanged admission before another live run. Shadow C175 full report/mail read, identities recorded and incoming archived; C1139 source review requested.

Automatic approval review rejected deletion of the owned temporary test folders with blocked by policy and no detailed reason. The command did not run. The folders remain inventoried and sealed; no alternative deletion was attempted. This residue does not block independent harness work.

Evidence: artifacts/maintenance/harness-distinct-read-window-20261014/manifest.json. The production diff is separate from the unshipped prototype and sizing scripts.
