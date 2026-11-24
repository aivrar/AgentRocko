# C536: creative transcript paging and validation

The three transcript issues identified in the shadow auditor's C516 review are fixed in source. The Quiet Postcard remains completed and playable as recorded in C535. This checkpoint continues the creative operation; it is not installed-app qualification or a build.

## Changes

- Older transcript pages now return a forward cursor before the first excluded user input. A late result on an older turn cannot cause that cursor to skip a newer input inside the older turn's terminal span.
- The transcript's stream descriptor is read after its projected correlations. An event appended during projection is covered by the returned stream head. The same single descriptor read and bounded pagination remain; no lock or transaction was added.
- The UI rejects turns beyond the declared stream head and duplicate request identities within a single page before merging. Valid overlapping turn spans and repeated identities across refresh pages remain supported.
- The existing `vme-creator-resume` example now explicitly distinguishes authorized retries of confirmed failed/cancelled renders from indeterminate render outcomes, which must be inspected first. This addresses GR-F01 without changing runtime retries or approvals.

Source scope: `OrchestratorFabric.transcript`, conversation response validation, two meaningful backend regressions, two UI validation regressions, one example note and its generated manifest/OpenAPI references. No routing policy, model instructions, tool catalog, dependency, permission or production schema changed.

## Verification and self-audit

The two backend regressions and two UI negative cases fail before the fixes. Final targeted checks pass: 4 transcript/authority cases, 68 conversation-client cases and 15 contract cases. Ruff is clean. The existing master-chat case exercises normal transcript pagination and replay after restart. The backend paging tests use real saved events, production-stage inputs and a late cancellation; no model runs.

AST comparison confirms that the rest of `orchestrator_fabric.py` is unchanged. Byte comparisons preserve every unchanged line ending. The generated contract comparison has exactly seven changed leaves: the example note, its OpenAPI copy, and dependent sizes/digests. The 120-schema inventory is unchanged.

One helper error is retained: the first contract-generation scratch directory omitted the existing schema inventory, causing two contract tests to fail. Generation was corrected with the full inventory before a source restart. Only those two affected tests were repeated; the other 13 successful checks were not. A subsequent helper assertion incorrectly expected four changed leaves instead of the seven above; it wrote nothing and was corrected. Neither error changed runtime behavior.

Evidence: [packet](artifacts/maintenance/creative-transcript-pagination-consistency-20261006/manifest.json). It includes before/final test logs, originals, final copies, scope/ending checks and the contract leaf comparison. Temporary pytest folders and redundant generator copies are excluded from the sealed manifest.

## Continue

Warm-restart only the isolated source app, check its updated conversation history in the visible browser, then continue the next creative qualification. Do not rebuild or activate the installed app. One-prompt autonomy on normal Rocko, independent perception, held-out skill reuse and the remaining engine/recovery gates stay open on the execution plan.
