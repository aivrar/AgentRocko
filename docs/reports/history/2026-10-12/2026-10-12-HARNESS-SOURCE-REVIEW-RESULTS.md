# C1015: reviewers receive saved public sources

New workflow reviews now receive exact host-recorded public results, bound to the worker output and its actual tool receipts. The worker cannot select or replace these records by writing a URL, quote or hash in its answer. No network call or additional permission is needed. New workflow context 7 persists this behavior; saved contexts 1-6 retain their original prompts and citations. Routing and tool catalogs did not change.

## Implemented and checked

- The bounded source bundle follows the completed attempt's indexed outcome and verifies preparation, terminal and result identity. The combined citation binds the answer and saved source results. Search snippets, failed calls, partial pages and distinct snapshots remain distinct; source text is untrusted data.
- The evidence cap is 128 KiB, inside the existing 256 KiB whole prompt bound. Oversized evidence is refused without silently omitting sources. This does not promise every allowed research task fits.
- Both review reconstruction paths use the same bundle citation. Nested public continuations retain their original lifecycle/output citation and explicitly report unavailable public-source coverage.
- Public page reads now reject missing/non-success HTTP status and navigation changes before extraction can be treated as source evidence. Old search/news contracts and saved page receipts are unchanged.

## Verification

153 targeted Python tests passed in 260.42 seconds before the final two narrow auditor corrections. Those final denied-receipt/nested branches were then verified by 10 passing relevant cases plus the final six-case source-review file (overlapping results, not additive totals). All six final source-review cases pass, including both nested variants. No UI code changed, so successful UI suites were not repeated.

48 preimage/current legacy prompt-and-citation comparisons are byte-identical across old contexts and optional inputs. Unchanged line endings and pyproject.toml are preserved. Ten source/test files are listed with exact preimages and hashes in the packet.

Two real Grok medium reviews used production-built reviewer requests and the exact saved R4 documentation. Case A rejected a planted Python 3.12 quote because the host source said 3.13 (28.36 seconds); case B approved the correct 3.13 answer (18.50 seconds). Both cited the exact combined evidence hash. This was a bounded reviewer diagnostic with a scripted worker and replayed source, not another autonomous worker or browser qualification. No new page fetch was performed. The subsequent denied/nested edits do not affect either captured request; no extra model call was used.

Initial edit scripts made incorrect newline assumptions and one test began on a partial edit; logs are retained. A subsequent integration check caught omitted citation reconstruction callbacks, then a wrong stream lookup. Both are fixed. Two test-fixture mistakes (legacy config reservation and trying to construct an invalid hashed event) were corrected. These intermediate failures are not product passes.

## Shadow audit and limits

C101 and C102 letters and full linked reports were read, hash-acknowledged, and archived. Their HTTP-status, review-source, nested-coverage and denied-receipt observations were addressed within this slice.

Public browser DNS validation still does not prove that the browser's connection uses the checked address. This inherited transport boundary is open and is not covered by the mocked private-target tests or the successful R4 page read. No hostile-network qualification is claimed. The next network work must resolve this before further public-reader security claims.

Textual fake tool calls, broader small-worker reliability, useful learned procedures and high completion cost remain on the active roadmap. No all-model or 10/10 claim. No app distro build, installation or activation.

The source UI, managed Qwen instance and one governed visible Edge window remain running for continued work; no cleanup is claimed. The two reviewer CLI processes ended and their temporary prompt folder is empty.

Evidence: `artifacts/maintenance/harness-source-review-20261012/checkpoint-C1015/manifest.json`.
