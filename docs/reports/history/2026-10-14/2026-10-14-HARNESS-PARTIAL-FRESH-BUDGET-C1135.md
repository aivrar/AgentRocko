# C1135: preserve fitting evidence from an oversized read batch

New API-mediated runs save reply-budget policy 3. If neither two nor one complete recent exchange fits beside the existing 2,048-token reply floor, AR now sizes the whole latest results that do fit, in call order. It uses the same restoration routine as the final bounded projection. Unfitting results retain exact archive references; no source text is truncated. The remaining room goes back to the reply, up to the caller's ceiling. If no extra result fits, the original ceiling remains.

Saved policies 1 and 2, unmarked runs and CLI-owned context remain unchanged. No tool catalog, workflow deadline, grant, retry count, model profile or routing policy changes.

## Verification

- Before: two new behavior cases fail, three legacy/no-benefit cases pass. The final suite adds large-first ordering coverage.
- Final: 78 focused tests pass in 39.06 seconds. Includes full HTTP request bounds, exact source retention, partial batch replay, old allocations, mixed archive-page siblings, endpoint-counted budgets, historical rollover and version32 file recall.
- An intermediate run caught my comparison of a malformed string marker using `>=`; membership checking fixes that regression. Failed log retained. No final source edits after the successful test run.
- All 36 sealed historical projection hashes reproduce exactly after sharing the existing latest-result restoration routine.
- The specific C1132 repair-turn replay keeps five complete results instead of two. Reply reserve changes from 6,000 to 2,317 tokens; message budget from 20,703 to 31,752 bytes. Full latest batch needs 34,723 bytes and remains too large. This replay uses the observed budget plus the existing estimator delta; it is not an independent full route-envelope reconstruction or a measured model speedup. Full-envelope limits are covered by the runner tests.
- Self-audit: original ceilings preserved when no extra evidence fits, required context/receipts and original archive bytes retained, deterministic crash replay, no permission widening, old allocations unchanged. C171/FULL241 whole-read and archived with exact identities.

Evidence: `artifacts/maintenance/harness-partial-fresh-budget-20261014/manifest.json`. No live model call or distro build. Broader harness operation continues: repair framing and duplicated assignment are the next related change, followed by one bounded UI qualification. Ratings remain judgments at their existing values until behavioral evidence supports a change.
