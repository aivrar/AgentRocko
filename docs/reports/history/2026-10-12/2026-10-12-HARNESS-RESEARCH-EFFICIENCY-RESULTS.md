# C1021: research completion and bounded result previews

Three material residuals from the shadow review are corrected in source. No model run, app build, installation or permission expansion was needed for these fixes.

Packet: `artifacts/maintenance/harness-research-efficiency-20261012/`.

## Changes

1. **News extraction verifies HTTP success and page identity.** The older news path now uses the same strict page-read check as the direct source reader. Error responses, missing/malformed status and a navigation change cannot become extracted article evidence. Successful articles include the observed HTTP status. Search-provider behavior and stored old results are unchanged.
2. **Unexecuted tool syntax cannot finish a new research assignment.** Fresh research runs save final-format policy 2. The existing narrow detector rejects an answer consisting solely of a known unexecuted tool-call template even when tools remain available. It does not execute the text, add a retry, or spend an independent reviewer call. Quoted syntax, explanatory prose, unknown examples and other roles retain their existing behavior. Saved policy 1 retains its closed-tool-only rule; absent-marker history retains its old behavior.
3. **Operation previews use their remaining byte budget.** The existing first-pass admitted workload set and order are preserved. A second pass extends those previews using spare space within the same 16,000 serialized UTF-8 page-byte cap. It reuses verified artifact bytes and model provenance; there is no additional artifact read for extension. A complete page is checked before partial-page sizing because completion removes continuation metadata. Peer previews are not displaced. Read permission is checked before content and again before returning.

The page-byte cap covers the sum of page objects, not the entire operation response. The eight-workload ceiling is unchanged; eight full 2,000-character pages do not necessarily fit once metadata and escaping count. No saved tool result or historical completion notice is rewritten. No tool-catalog, API-definition, routing-policy or dependency file changed.

## Verification and self-audit

**93 distinct targeted cases pass across the relevant final runs**, including source extraction, real workflow rejection before review, old result replay, operation observation, partial-work permissions, model provenance and preview capacity. Counts are reconciled in `test-scope.txt`; do not add overlapping logs.

- Main run: 64 passed and six new article fixtures failed because the fixtures omitted the deadline normally supplied by the public request path. Production paths were not changed to accommodate that mistake.
- Corrected final article/search/workflow/exhaustion run: 43 passed; 15 overlap the successful main cases.
- Added exact-budget completion case: one passed. It covers a 16,000-byte complete page whose penultimate partial page would exceed the budget because it still needs continuation metadata.
- Before-change evidence: four preview regressions failed; open-tool direct and workflow regressions failed; all six corrected article cases fail against the saved original module. Initial invalid-fixture logs remain preserved and are not counted as defect reproductions.

Tests cover multibyte/combining characters, JSON escaping, exact continuation offsets, preserving admitted peers, one artifact read per output and revocation during the read. Source diffs and unchanged line endings were reviewed. One newly added conditional line was restored to its surrounding CRLF after the main run; AST equality is recorded in `newline-only.json`. This changes no executable behavior. All other final semantic edits precede their passing tests. `pyproject.toml` remains `2a7c58710a429ca95a668407bff1a14b0ec5313b316464b6a898bc0220cace8d`.

The R4 evidence established an unnecessary missing-tail lookup: its 2,847-character research answer and 1,707-character review fit together in the existing cap. The new regression represents that shape. It does not claim a measured live saving of the earlier lookup's 10.5 seconds or 47K reported tokens; the model may still choose other reads.

## Shadow review and remaining limits

C106 and C107 were fully read with their linked reports, exact identities acknowledged, and incoming letters archived. C107 supports the earlier C1019 selector/DNS corrections and C1018 results. Its verdict does not automatically cover C1021; the final packet is separately nominated.

C107 corrects diagnostic wording: the standalone native log contains Chromium **Failed parsing rule** DNS-mapper errors as well as a successful open/close. These are retained separately from general environment warnings. The presence of a launch flag does not prove the mapper parsed or disabled all browser DNS. The owned numeric TCP proxy remains the tested boundary; no bypass or cold-start cause was established.

Four other shadow items remain qualified limits, not demonstrated task blockers: installer pressure/commit timing, unmeasured host-prefix cache churn, implicit modal backdrop discovery, and an unconfirmed mixed Media/workflow artifact destination. A focused native modal observation confirms that ordinary visibility/disabled properties do not reveal the browser's implicit inert backdrop. No focus-order heuristic or speculative snapshot patch is included here. The existing explicit-inert behavior is unchanged.

Automatic approval review rejected deletion of `artifacts/maintenance/harness-browser-concurrency-20261012/linux-test-runner` with “blocked by policy,” without a detailed reason. The inactive scratch copy is retained; no alternate deletion was attempted. This did not block fixes or verification.
